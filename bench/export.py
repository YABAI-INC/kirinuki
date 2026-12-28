"""Make the network files the app uses from their sources: python bench/export.py words|large|large-onnx|small ...

words        text half of mistralai/Mistral-Multimodal-Embed-1B in 8 bits, OpenVINO
large        its picture half as it is, for PyTorch
large-onnx   the same in half precision, for ONNX Runtime
small        the picture half of timm/PE-Core-B-16 in 8 bits, OpenVINO
small-words  its text half
Then: python bench/export.py list, which writes kirinuki/weights.json."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
p = argparse.ArgumentParser()
p.add_argument("what", choices=["words", "large", "large-onnx", "small", "small-words", "list"])
p.add_argument("--source", type=Path, help="folder of mistralai/Mistral-Multimodal-Embed-1B; for small and small-words, of timm/PE-Core-B-16")
p.add_argument("--size", type=int, default=192, help="side of the pictures small looks at, a multiple of 16")
p.add_argument("--pictures", type=Path, help="a .npy with uint8 RGB pictures (n, h, w, 3), to set the 8-bit ranges of small")
p.add_argument("--out", type=Path, default=Path("data/models/v1"))
a = p.parse_args()
a.out.mkdir(parents=True, exist_ok=True)

if a.what == "list":
    known = {k: v for k, v in json.loads(Path("kirinuki/weights.json").read_text()).items() if "url" in v}  # fetched from their makers
    for f in sorted(a.out.iterdir()):
        if f.suffix != ".part" and f.name not in known:
            with open(f, "rb") as h:
                known[f.name] = dict(size=f.stat().st_size, sha256=hashlib.file_digest(h, "sha256").hexdigest())
    Path("kirinuki/weights.json").write_text(json.dumps(known, indent=1) + "\n")
    print(json.dumps(known, indent=1))
    raise SystemExit

import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402
from torch import nn  # noqa: E402

from kirinuki import models, nets  # noqa: E402


def onnx(net, args, file, names, moving):
    torch.onnx.export(net.eval(), args, str(file), input_names=names, output_names=["y"], dynamic_axes=moving, opset_version=18, dynamo=False)


def weights():
    from safetensors.torch import load_file
    return load_file(a.source / "model.safetensors")


class Words(nn.Module):
    """The text half for one sentence at a time, which always ends with the end mark, so no padding and no search for it."""

    def __init__(self, state, dim=1792, heads=14, hidden=4864, depth=14, theta=1e6):
        super().__init__()
        self.per_head, self.theta = dim // heads, theta
        self.embed_tokens = nn.Embedding(131072, dim)
        self.layers = nn.ModuleList(nets.Block(dim, heads, hidden, causal=True) for _ in range(depth))
        self.norm, self.text_projection = nets.Norm(dim), nn.Linear(dim, 1024, bias=False)
        self.load_state_dict({k.removeprefix("text_model."): v.float() for k, v in state.items() if k.startswith("text_model.")})

    def forward(self, ids):
        x, n = self.embed_tokens(ids), ids.shape[1]
        f = self.theta ** (-torch.arange(0, self.per_head, 2).float() / self.per_head)
        angle = torch.arange(n)[:, None].float() * f
        for layer in self.layers:
            x = layer(x, angle.cos(), angle.sin())
        return F.normalize(self.text_projection(self.norm(x[:, -1])), dim=-1)


with torch.inference_mode():
    if a.what == "large":
        from safetensors.torch import save_file
        save_file({k.removeprefix("vision_model."): v.bfloat16().contiguous() for k, v in weights().items() if k.startswith("vision_model.")},
                  a.out / "large.safetensors")
    elif a.what == "words":
        import nncf
        import openvino
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory(dir=a.out) as d:
            onnx(Words(weights()), (torch.tensor([[1, 5000, 6000, 2]]),), Path(d, "w.onnx"), ["ids"], {"ids": {0: "n", 1: "words"}})
            m = nncf.compress_weights(openvino.Core().read_model(str(Path(d, "w.onnx"))), mode=nncf.CompressWeightsMode.INT8_SYM)
            openvino.save_model(m, a.out / "words.xml")
        shutil.copy(a.source / "tokenizer.json", a.out)
    elif a.what == "large-onnx":
        class Half(nn.Module):
            def __init__(self):
                super().__init__()
                self.colour, self.net = nets.Colour(), nets.large(weights(), torch.float16).cuda()

            def forward(self, x, down, across):
                """Resizing is two matrix products. The app fixes n, h and w when it opens the file, which DirectML needs to be fast."""
                return self.net((down @ self.colour(x) @ across.T).clamp(0, 1))

        onnx(Half().cuda(), (torch.zeros(2, 3, 256, 256, dtype=torch.uint8).cuda(), torch.zeros(168, 256).cuda(), torch.zeros(308, 256).cuda()), a.out / "large.onnx",
             ["x", "down", "across"], {"x": {0: "n"}, "down": {0: "h"}, "across": {0: "w"}, "y": {0: "n"}})
    elif a.what == "small-words":
        import nncf
        import openvino
        import open_clip
        import shutil
        import tempfile
        m = open_clip.create_model_and_transforms(f"local-dir:{a.source}")[0].float().eval()

        class Text(nn.Module):
            """The same sums as in open_clip, which cannot be exported as it is, for one sentence that ends with the end mark"""
            def __init__(self):
                super().__init__()
                self.t = m.text if hasattr(m, "text") else m

            def forward(self, ids):
                t, n = self.t, ids.shape[1]
                x = t.token_embedding(ids) + t.positional_embedding[:n]
                for b in t.transformer.resblocks:
                    a, h = b.attn, b.ln_1(x)
                    q, k, v = (y.view(1, n, a.num_heads, -1).transpose(1, 2) for y in F.linear(h, a.in_proj_weight, a.in_proj_bias).chunk(3, -1))
                    x = x + a.out_proj(F.scaled_dot_product_attention(q, k, v, is_causal=True).transpose(1, 2).reshape(1, n, -1))
                    x = x + b.mlp(b.ln_2(x))
                x = t.ln_final(x)[:, -1]
                return F.normalize(t.text_projection(x) if isinstance(t.text_projection, nn.Module) else x @ t.text_projection, dim=-1)
        ids = open_clip.get_tokenizer(f"local-dir:{a.source}")(["a red car in the rain at night"])
        n = int(ids.argmax()) + 1
        assert (Text()(ids[:, :n]) - F.normalize(m.encode_text(ids), dim=-1)).abs().max() < 1e-4
        with tempfile.TemporaryDirectory(dir=a.out) as d:
            onnx(Text(), (torch.tensor([[49406, 320, 736, 1615, 49407]]),), Path(d, "w.onnx"), ["ids"], {"ids": {1: "words"}})
            openvino.save_model(nncf.compress_weights(openvino.Core().read_model(str(Path(d, "w.onnx"))), mode=nncf.CompressWeightsMode.INT8_SYM), a.out / "small-words.xml")
        shutil.copy(a.source / "tokenizer.json", a.out / "small-tokenizer.json")
    else:
        import nncf
        import numpy as np
        import openvino
        import open_clip
        import tempfile
        tower = open_clip.create_model_and_transforms(f"local-dir:{a.source}")[0].float().eval().visual
        tower.trunk.set_input_size(img_size=(a.size, a.size))

        class Small(nn.Module):
            def __init__(self):
                super().__init__()
                self.colour, self.v = nets.Colour(), tower
                self.register_buffer("resize", torch.from_numpy(models._resize(256, a.size)))

            def forward(self, x):
                return F.normalize(self.v((self.resize @ self.colour(x) @ self.resize.T).clamp(0, 1) * 2 - 1).float(), dim=-1)
        net = Small().eval()
        rgb = torch.from_numpy(np.load(a.pictures)[:300]).permute(0, 3, 1, 2).float()
        back = torch.linalg.inv(net.colour.m[:, :, 0, 0])
        rgb = F.interpolate(rgb, size=(256, 256), mode="bilinear", antialias=True)
        yuv = (torch.einsum("ij,njhw->nihw", back, rgb) + net.colour.zero).round().clamp(0, 255).byte().numpy()
        with tempfile.TemporaryDirectory(dir=a.out) as d:
            onnx(net, (torch.from_numpy(yuv[:1]),), Path(d, "s.onnx"), ["x"], {"x": {0: "n"}, "y": {0: "n"}})
            m = nncf.quantize(openvino.Core().read_model(str(Path(d, "s.onnx"))), nncf.Dataset([v[None] for v in yuv]),
                              model_type=nncf.ModelType.TRANSFORMER, preset=nncf.QuantizationPreset.MIXED, subset_size=300)
            openvino.save_model(m, a.out / "small.xml")
print("saved", *(f"{f.name} {f.stat().st_size >> 20} MB" for f in sorted(a.out.iterdir()) if f.is_file()))
