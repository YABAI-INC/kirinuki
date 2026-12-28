# Using an AMD card

**On Windows there is nothing to do.** The installed program uses any card with DirectX 12 for the larger network and for reading video: 62 times real time on an RX 9070. This page is for Linux and WSL, where the larger network needs AMD's ROCm.

Your index, accounts and videos do not depend on the graphics card. Nothing needs to be indexed again after a swap.

**Status:** in use on an RX 9070 with Windows 11, WSL and ROCm 7.2.1. The app checks every video path against a reference picture on your machine before using it, so a path that does not work is skipped, not trusted.

| Part | On AMD it uses | Measured on the RX 9070 |
|---|---|---|
| Search, picture indexing | PyTorch built for ROCm 7.2.1 | 48x real time over 66 minutes in three formats, 59x over a library of 153 hours while other work ran |
| Speech to text | Whisper through PyTorch | 27x real time on a 7 minute sample |
| Reading video, WSL | Windows ffmpeg with D3D11 | Works for H.264, HEVC and AV1 |
| Writing clips, WSL | Windows ffmpeg with AMF | About half a second for a 6 second clip, usually faster than the processor |
| Compression, WSL | Windows ffmpeg with AMF, 10-bit HEVC | 8x real time |
| Native Linux | VAAPI | Not tested. Falls back to the processor |

AMD's own scaler (`vpp_amf`) is not used: it fails to start with this driver and ffmpeg. The same ffmpeg also ruins the picture when it converts 8-bit video straight to the card's 10-bit format, so compression converts in two steps.

## Setting up

1. **Windows 11.** AMD lists only Windows 11 for ROCm in WSL. Without it, the smaller network runs on the processor, at about 44 times real time. Native Ubuntu 24.04 is the alternative.
2. **Driver.** Install AMD Adrenalin 26.2.2 or newer in Windows.
3. **ROCm, in Ubuntu.** These are AMD's published steps for 7.2.1, with the kernel driver left out because WSL uses the Windows one:

       wget https://repo.radeon.com/amdgpu-install/7.2.1/ubuntu/noble/amdgpu-install_7.2.1.70201-1_all.deb
       sudo apt install ./amdgpu-install_7.2.1.70201-1_all.deb && sudo apt update
       sudo amdgpu-install -y --usecase=rocm --no-dkms
       wget https://github.com/ROCm/librocdxg/releases/download/v1.2.2/rocdxg-roct_1.2.2_amd64.deb
       sudo dpkg -i rocdxg-roct_1.2.2_amd64.deb
       HSA_ENABLE_DXG_DETECTION=1 rocminfo | grep gfx      # should print a gfx name

   On native Linux, skip the `rocdxg` package, leave out `--no-dkms`, run `sudo usermod -aG render,video $USER` and reboot.
4. **Windows ffmpeg** (WSL only). Install a full build as `C:\ffmpeg\bin\ffmpeg.exe`, or set `KIRINUKI_WINDOWS_FFMPEG` to its path.
5. `./setup-amd.sh`, then `./run.sh`. Settings, Hardware shows what is in use.

## If something is off

- `./python.sh -m kirinuki hardware` repeats the check and says why each path was rejected.
- `KIRINUKI_VIDEO=d3d11`, `amf`, `vaapi`, `cuda` or `cpu` forces a video path. Settings has the same choice.
- `KIRINUKI_SPEECH=torch` or `ct2` forces a speech engine.
- `KIRINUKI_VENV=.venv` starts with the NVIDIA setup.

## Sources

- [AMD: ROCm on WSL](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/docs/install/installrad/wsl/howto_wsl.html)
- [AMD: supported versions on WSL](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/docs/compatibility/compatibilityrad/wsl/wsl_compatibility.html)
- [AMD: PyTorch install](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/docs/install/installrad/native_linux/install-pytorch.html)
- [librocdxg: Windows 11 and RX 9070 in its compatibility table](https://github.com/ROCm/librocdxg)
