# Benchmarks

December 2026. Kirinuki 3 on a Ryzen 9800X3D and a Radeon RX 9070, unless a table says otherwise.

**mAP** is mean average precision over shots labelled by eye: 1.0 means every right shot came before every wrong one. There are 85 searches over 1,130 shots in 66 minutes of video. 55 were used while tuning. 30, on two shows, were never used for a decision and are listed as *unseen*. The labels were written before any network was run on them. They are few, and mostly animation, so differences under 0.02 mean little. Repeat it with [bench/score.py](../bench/score.py).

## How good the search is

Measured through the app itself, with everything the app does to a picture:

| | All | Tuning | Unseen | First result right |
|---|---|---|---|---|
| Kirinuki 2, SigLIP2 so400m | 0.831 | 0.786 | 0.914 | |
| **Large**, for graphics cards | **0.841** | 0.787 | **0.941** | 86% |
| **Small**, for any computer | 0.782 | 0.742 | 0.856 | 85% |
| Small, first quick look | 0.590 | | | |

Large is a little better than version 2. Small is worse than both, and makes up for it by not needing a graphics card.

## How fast it is

66 minutes of 1080p H.264, HEVC and AV1:

| | Searchable after | Fully indexed after | Times real time |
|---|---|---|---|
| Large, RX 9070, Windows | | 64 s | 62 |
| Large, RX 9070, Linux in WSL | | 82 s | 48 |
| Small, no graphics card, 6 cores | about 50 s | about 110 s | 44 for the full index, 98 for the quick look |
| Small, Windows, the card only decodes | 21 s | 92 s | 43, and 190 for the quick look |
| Kirinuki 2 without a graphics card | | about an hour | 1 |

Over 153 hours of video (290,000 pictures), a search with Large takes about 115 ms from request to answer, and 50 ms when the words were searched before. Indexing those 153 hours in WSL took 2.6 hours, 59 times real time, while the computer also did other work. Memory peaks at 820 MB without a graphics card.

Optional extras, on the processor, for the same 66 minutes: faces 52 s on Windows and up to 120 s in WSL, text on screen 41 s. A photo takes 0.1 s.

### Could it be 100 times faster?

Without a graphics card it is: 98 times real time until a video can be searched, where version 2 managed about 1. The full index is 44 times as fast as before, not 100. What is left is mostly decoding, and each way of decoding less costs results:

| Read | Speed on 4 cores | Consequence |
|---|---|---|
| Every frame that others depend on | 28 to 88 times real time | The full index |
| Only frames likely to start a shot | 230 to 659 times | The quick look: finds the shots, less accurate |

So the app does both. The quick look makes everything searchable, and the full index replaces it while you work.

## Sorting faces into people

Measured on 139 videos, about 74 hours of series and films, live action and drawn:

| | Before | Now |
|---|---|---|
| Groups seen three times or more | 2,734 | 1,076 |
| Sorting everybody again | | 4 s |
| Scanning a 53 minute live action episode for both kinds of face | 97 s | 43 s |
| Scanning a 24 minute drawn episode | 22 to 25 s | 20 to 22 s |

Two things made the difference. Each shot is now searched for one kind of face, real or drawn, as the picture index tells which it is; looking for both found most people twice. And groups are compared by their middle instead of by the average over all pairs of faces, with two rules that keep strangers apart: people seen in the same picture are never one person, and people from different series have to be more alike.

Measured again on 102 videos, with 5,520 real and 26,621 drawn faces. Real faces that the detector is less than 87% sure of are mostly blurred, dark or turned away, and look like each other whoever they are. They no longer make or join groups. Each is given to a person seen clearly if it is alike enough (.50), or to nobody:

| Real faces | Before | Now |
|---|---|---|
| Groups | 438 | 223 |
| Groups seen three times or more | 110 | 57 |
| Pairs in one picture that were sorted as one person | 7 of 1,087 | 1 of 610 |
| Faces that belong to nobody | 0 | 874 |

By eye, seven of the 18 largest groups were mixtures before. For drawn faces the limits were checked and stay as they were: groups alike by .82 or more are mostly one character, and below .79 mostly not.

Groups that are less alike are offered on the People page and not joined. Judged by eye, about half of those offers are right for drawn faces and fewer for real ones. What stays split is mostly blurred, dark or seen from the side.

## Which networks were tried

One picture from the middle of each shot, so these numbers compare networks with each other, not with the tables above. MSR-VTT is a public test with 1,000 ordinary clips; the number is how often the right one of 1,000 comes first.

| Network | mAP | MSR-VTT |
|---|---|---|
| **Mistral-Multimodal-Embed-1B** at 224 px, now Large | 0.910 to 0.918 | 0.455 |
| SigLIP2 so400m, in version 2 | 0.887 | 0.436 |
| PE-Core-L-14 at 336 px | 0.884 | 0.491 |
| **PE-Core-B-16**, now Small | 0.847 | 0.457 |
| SigLIP2 B/16 | 0.846 | 0.382 |
| SigLIP2 B/32 | 0.789 | 0.354 |
| PE-Core-S-16 at 384 px | 0.785 | |
| TinyCLIP | 0.720 | |

Not considered, because their licences do not let everybody use them: Apple MobileCLIP, jina-clip-v2, and InsightFace for faces.

Small at other sizes: 256 px 0.839, 224 px 0.847, **192 px 0.841**, 176 px 0.824, 160 px 0.804. 192 px costs a quarter less work than 224.

### Training it further did not help enough

Three attempts taught PE-Core-B-16 from the larger network. The rule, set beforehand, was that both tests have to improve.

| Attempt | mAP | MSR-VTT | Kept |
|---|---|---|---|
| At 224 px, used at 224 | 0.839 to 0.865 | 0.458 to 0.451 | No |
| The same, used at 192 px | +0.017 (95% interval 0.001 to 0.034) | 0.446 to 0.441 | No |
| At 192 px | 0.839 to 0.843 | 0.446 to 0.443 | No |
| Average of old and new weights | 0.847 | 0.447 | No |

It got better at animation and slightly worse at everything else, so the published network is used as it is.

## Text on screen

48 lines per size were drawn on real frames, in several scripts, and read back:

| Network | Read exactly, smallest text (14 px) | Largest | Per picture |
|---|---|---|---|
| **PP-OCRv6 small** | 43 of 48 | 47 of 48 | 31 to 38 ms |
| PP-OCRv6 tiny | 27 | 38 | 19 ms |

## Against other programs

[A comparison by the maker of Jumper](https://getjumper.io/blog/best_ai_video_search_tools_comparison_2026), another search tool, gave Premiere Pro's own search 68 of 92 points and its own product 84. That test was not run here, and Kirinuki has not been compared with Premiere Pro directly: its search has no way in for a script.

## Older measurements that still hold

From version 2 on an RTX 3070:

- 4 bits per value cost nothing measurable, 3 bits 0.009, and 2 bits up to 0.063. That is why a picture takes 512 bytes.
- Looking at 3.6 times more frames did not help (0.813 against 0.814).
- A language model that looked at the top 20 again stayed within the noise (0.856 against 0.841) and needed 4.5 GB of graphics memory.
- Skipping AV1 packets that nothing refers to saves about 40% of the decoding, with identical pictures.
- Whisper small writes down speech at 104 times real time through CTranslate2 on NVIDIA. An RX 9070 manages 27 through PyTorch.
