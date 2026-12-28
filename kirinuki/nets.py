"""The large picture network in PyTorch, for graphics cards and for making the files in bench/export.py: the vision half of Mistral
Multimodal Embed 1B ("Clipstral", Apache 2.0). It takes the 256x256 planar YUV pictures the readers make."""
import torch
import torch.nn.functional as F
from torch import nn

LARGE = dict(dim=1024, heads=8, hidden=4096, depth=24, patch=14, out=1024)
MEAN, STD = (0.48145466, 0.4578275, 0.40821073), (0.26862954, 0.26130258, 0.27577711)


class Colour(nn.Module):
    """uint8 (n, 3, h, w) BT.709 limited-range YUV -> RGB 0..1"""

    def __init__(self):
        super().__init__()
        self.register_buffer("m", torch.tensor([[1.164384, 0, 1.792741], [1.164384, -0.213249, -0.532909], [1.164384, 2.112402, 0]])[:, :, None, None], False)
        self.register_buffer("zero", torch.tensor([16., 128., 128.])[None, :, None, None], False)

    def forward(self, x):
        return (F.conv2d(x.float() - self.zero, self.m) / 255).clamp(0, 1)


class Norm(nn.Module):
    def __init__(self, dim):
        super().__init__()
        self.weight = nn.Parameter(torch.ones(dim))

    def forward(self, x):
        if not torch.onnx.is_in_onnx_export():
            return F.rms_norm(x.float(), (x.shape[-1],), eps=1e-5).type_as(x) * self.weight
        y = x.float()
        return (y * torch.rsqrt(y.pow(2).mean(-1, keepdim=True) + 1e-5)).type_as(x) * self.weight


class Block(nn.Module):
    def __init__(self, dim, heads, hidden, causal=False):
        super().__init__()
        self.heads, self.causal = heads, causal
        self.input_layernorm, self.post_attention_layernorm = Norm(dim), Norm(dim)
        self.self_attn = nn.ModuleDict({k: nn.Linear(dim, dim, bias=False) for k in ("q_proj", "k_proj", "v_proj", "o_proj")})
        self.mlp = nn.ModuleDict(dict(gate_proj=nn.Linear(dim, hidden, bias=False), up_proj=nn.Linear(dim, hidden, bias=False),
                                      down_proj=nn.Linear(hidden, dim, bias=False)))

    def forward(self, x, cos, sin):
        b, n, d = x.shape
        h, a = self.input_layernorm(x), self.self_attn
        q, k, v = (a[p](h).view(b, n, self.heads, -1).transpose(1, 2) for p in ("q_proj", "k_proj", "v_proj"))

        def turn(t):  # pairs of neighbouring values are rotated by the position of the patch
            e, o = t[..., ::2], t[..., 1::2]
            return torch.stack((e * cos - o * sin, e * sin + o * cos), -1).flatten(-2)
        x = x + a["o_proj"](F.scaled_dot_product_attention(turn(q), turn(k), v, is_causal=self.causal).transpose(1, 2).reshape(b, n, d))
        h, m = self.post_attention_layernorm(x), self.mlp
        return x + m["down_proj"](F.silu(m["gate_proj"](h)) * m["up_proj"](h))


class Large(nn.Module):
    def __init__(self, dim, heads, hidden, depth, patch, out):
        super().__init__()
        self.patch, self.per_head = patch, dim // heads
        self.patch_conv = nn.Conv2d(3, dim, patch, patch, bias=False)
        self.ln_pre, self.pre_mm_projector_norm, self.contrastive_pre_norm = Norm(dim), Norm(dim), Norm(dim)
        self.layers = nn.ModuleList(Block(dim, heads, hidden) for _ in range(depth))
        self.patch_merger = nn.ModuleDict(dict(merging_layer=nn.Linear(dim * 4, dim, bias=False)))
        self.visual_projection = nn.Linear(dim, out, bias=False)

    def forward(self, x):
        """RGB 0..1 (n, 3, h, w), sides multiples of 28 -> unit vectors"""
        mean, std = (torch.tensor(v, device=x.device)[None, :, None, None] for v in (MEAN, STD))
        x = self.patch_conv(((x - mean) / std).to(self.patch_conv.weight.dtype))
        b, d, h, w = x.shape
        x = self.ln_pre(x.flatten(2).transpose(1, 2))
        f = 1e4 ** (-torch.arange(0, self.per_head, 2, device=x.device).float() / self.per_head)
        rows, cols = torch.arange(h, device=x.device).float()[:, None] * f[::2], torch.arange(w, device=x.device).float()[:, None] * f[1::2]
        angle = torch.cat((rows[:, None].expand(h, w, -1), cols[None].expand(h, w, -1)), -1).reshape(h * w, -1)
        cos, sin = angle.cos().to(x.dtype), angle.sin().to(x.dtype)
        for layer in self.layers:
            x = layer(x, cos, sin)
        x = self.pre_mm_projector_norm(x).view(b, h // 2, 2, w // 2, 2, d).permute(0, 1, 3, 5, 2, 4).reshape(b, h * w // 4, d * 4)
        x = self.contrastive_pre_norm(self.patch_merger["merging_layer"](x)).amax(1)
        return F.normalize(self.visual_projection(x).float(), dim=-1)


class Pictures(nn.Module):
    """What the app calls: YUV pictures squeezed to a square in, vectors out. Large gets them back in their own proportions."""

    def __init__(self, net, shape=None):
        super().__init__()
        self.colour, self.net, self.shape = Colour(), net, shape

    def forward(self, x, shape=None):
        x, shape = self.colour(x), shape or self.shape
        if shape:
            return self.net(F.interpolate(x, size=shape, mode="bicubic", align_corners=False, antialias=not torch.onnx.is_in_onnx_export()).clamp(0, 1))
        return self.net(x)


def large(state, dtype=torch.float32):
    """From the weights of mistralai/Mistral-Multimodal-Embed-1B, whole or only the vision half."""
    with torch.device("meta"):
        net = Large(**LARGE)
    net.load_state_dict({k.removeprefix("vision_model."): v.to(dtype) for k, v in state.items()
                         if k.startswith("vision_model.") or not k.startswith(("text_model.", "temporal_encoder.", "logit_scale"))}, assign=True)
    return net.eval().requires_grad_(False)
