# Third-Party Notices

The current Joshua project license is the Apache License, Version 2.0.
See [LICENSE](LICENSE) and [NOTICE](NOTICE). For applicable material distributed
under the earlier MIT license, retain the
[historical MIT license and notice](LICENSE-MIT-HISTORICAL).

Third-party components and derived material are governed by their applicable
licenses, not relicensed by Joshua's project license. This inventory is a
non-exhaustive summary of dependency and attribution information, not a
complete software bill of materials or a clearance to distribute an artifact.
Use the exact upstream revision and its license terms for the component in use.

## Dependencies and Licenses (summary)

- ROS2 (Robot Operating System 2): Apache-2.0 — https://docs.ros.org/en/humble/
- Protocol Buffers: BSD-3-Clause — https://developers.google.com/protocol-buffers
- Bazel: Apache-2.0 — https://bazel.build/
- OpenCV: Apache-2.0 — https://opencv.org/
- Abseil C++: Apache-2.0
- Boost.Asio: BSL-1.0 — https://www.boost.org/LICENSE_1_0.txt
- gflags: BSD-3-Clause
- glog: BSD-3-Clause
- PyTorch: BSD-3-Clause — https://pytorch.org/
- Transformers (Hugging Face): Apache-2.0 — https://huggingface.co/transformers/
- NumPy: BSD-3-Clause — https://numpy.org/
- Pillow (PIL): HPND
- Pandas: BSD-3-Clause — https://pandas.pydata.org/
- PyArrow: Apache-2.0 — https://arrow.apache.org/
- libevdev: MIT — https://www.freedesktop.org/wiki/Software/libevdev/
- SOEM (Simple Open EtherCAT Master) v2.0.0: GPLv3 or commercial license — https://github.com/OpenEtherCATsociety/SOEM/tree/v2.0.0
- SOES (Simple Open EtherCAT Slave): GPLv2 with upstream linking exception — https://github.com/OpenEtherCATsociety/SOES/tree/6ef7b9415e936c061ad30626ca00004bdde2ac62

## SOEM

Joshua uses the SOEM C library for EtherCAT communication through the `@soem`
Bazel dependency, pinned to v2.0.0 in [MODULE.bazel](MODULE.bazel).

Upstream copyright notices:

- Copyright (C) 2005-2025 Speciaal Machinefabriek Ketels v.o.f.
- Copyright (C) 2005-2025 Arthur Ketels
- Copyright (C) 2009-2025 RT-Labs AB, Sweden

SOEM v2.0.0 is dual-licensed under the [GNU General Public License, version 3](https://www.gnu.org/licenses/gpl-3.0.html)
or a commercial license available from RT-Labs. See the
[upstream v2.0.0 license notice](https://github.com/OpenEtherCATsociety/SOEM/blob/v2.0.0/LICENSE.md)
for the applicable terms and commercial licensing contact. The exact upstream
notice is retained in [third_party/soem/LICENSE.md](third_party/soem/LICENSE.md).

The wrapper and patches do not grant a commercial license or remove GPL
obligations. Before distributing an artifact linked with SOEM, verify the
actual dependency graph and applicable GPLv3 or commercial terms. A runtime
preset that does not use EtherCAT does not itself establish that a binary
excludes SOEM.

## SOES

The distinct SOES firmware slave stack is pinned to
`6ef7b9415e936c061ad30626ca00004bdde2ac62` in
[MODULE.bazel](MODULE.bazel). Its upstream license is GPLv2 with a specific
linking exception; the exception does not remove the source-availability
requirements for the SOES material itself.

Upstream copyright notices:

- Copyright (C) 2007-2017 Arthur Ketels
- Copyright (C) 2012-2017 rt-labs

The upstream notice, including the exception and EtherCAT trademark notice,
is retained (blank-line whitespace normalized) in [third_party/soes/LICENSE](third_party/soes/LICENSE).
See the [pinned upstream LICENSE](https://github.com/OpenEtherCATsociety/SOES/blob/6ef7b9415e936c061ad30626ca00004bdde2ac62/LICENSE)
and the [SOES wrapper instructions](third_party/soes/AGENTS.md). Joshua applies
the patch recorded in that directory. For any distributed firmware containing
SOES, verify the exact license, source and notice obligations, including the
applicable patch and corresponding source. The external TI SDK and PRU firmware
have separate terms; their inclusion and redistribution rights must be reviewed
independently.

## Distribution review

Before distributing Joshua source or built artifacts, verify the dependencies
actually included at that revision and configuration. Keep a versioned component
inventory with upstream references, licenses, modifications, required notices,
and any applicable source or redistribution obligations. Include required license
texts and notices in distributions; an upstream link alone is not necessarily
sufficient. Review externally licensed SDKs, model weights, datasets, hardware
metadata and container packages separately. Exclude unresolved material from the
affected release artifact until its obligations are addressed.

## NVIDIA Jetson.GPIO pin mappings

The Orin Nano connector/line mapping in `robot/board/pin/profiles/jetson_orin_nano.cc` is
derived from NVIDIA Jetson.GPIO v2.1.12 `gpio_pin_data.py`:
https://github.com/NVIDIA/jetson-gpio/blob/v2.1.12/lib/python/Jetson/GPIO/gpio_pin_data.py

Copyright (c) 2018-2025, NVIDIA CORPORATION. All rights reserved.

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the "Software"),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
DEALINGS IN THE SOFTWARE.
