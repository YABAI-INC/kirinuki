# What Kirinuki is made with

Kirinuki's own code is under [AGPL-3.0](LICENSE). It uses these parts, which keep their own licences.

## Networks

Fetched on first use and checked against a fingerprint. None were trained for Kirinuki. "Converted" means the same network in a smaller or faster format, made by [bench/export.py](bench/export.py).

| What for | Network | Licence |
|---|---|---|
| Pictures and words, large | [Mistral-Multimodal-Embed-1B](https://huggingface.co/mistralai/Mistral-Multimodal-Embed-1B), converted | Apache-2.0 |
| Pictures and words, small | [PE-Core-B-16](https://huggingface.co/timm/PE-Core-B-16), converted | Apache-2.0 |
| Finding real faces | [YuNet](https://huggingface.co/opencv/face_detection_yunet) | MIT |
| Telling real faces apart | [SFace](https://huggingface.co/opencv/face_recognition_sface) | Apache-2.0 |
| Finding drawn faces | [deepghs anime face detection](https://huggingface.co/deepghs/anime_face_detection) | MIT |
| Telling drawn faces apart | [CCIP](https://huggingface.co/deepghs/ccip_onnx) | OpenRAIL: **has rules on what it may be used for** |
| Text on screen | [PP-OCRv6 small](https://huggingface.co/PaddlePaddle/PP-OCRv6_small_det_onnx) | Apache-2.0 |
| Speech | [Whisper](https://github.com/openai/whisper), through [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | MIT |

## Programs and libraries

| What | Licence |
|---|---|
| [ffmpeg](https://ffmpeg.org), in the packages as separate programs: builds by [BtbN](https://github.com/BtbN/FFmpeg-Builds) and [Martin Riedl](https://ffmpeg.martin-riedl.de) | GPL-3.0. Its licence is beside it in the package, and its source is at those addresses |
| [Python](https://www.python.org), built by [python-build-standalone](https://github.com/astral-sh/python-build-standalone) | PSF |
| [OpenVINO](https://github.com/openvinotoolkit/openvino) | Apache-2.0 |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime), [CTranslate2](https://github.com/OpenNMT/CTranslate2) | MIT |
| [pi-heif](https://github.com/bigcat88/pillow_heif) with libheif, for HEIC photos | BSD-3-Clause, LGPL-3.0 |
| [pyaaf2](https://github.com/markreidvfx/pyaaf2), for Avid | MIT |
| [rclone](https://rclone.org), fetched when you first connect to network or cloud storage | MIT |

All Python packages with their versions are in [packaging/lock.txt](packaging/lock.txt), and those of the web page in [web/package-lock.json](web/package-lock.json). Each brings its licence along.
