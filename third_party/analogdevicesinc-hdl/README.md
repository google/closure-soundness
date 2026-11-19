# `data_mover.v` and `2d_transfer.v`: Analog Devices `axi_dmac`, via Ettus Research

**Nothing from these projects is redistributed in this repository.** This
notice attributes the origin of the derived `dmac_data_mover` and
`dmac_2d_transfer` records in
[`data/oss_kill_regions.json`](../../data/oss_kill_regions.json); see
[`third_party/README.md`](../README.md) for what those records contain.

- **Upstream modules:** `data_mover.v` (module `dmac_data_mover`) and
  `2d_transfer.v` (module `dmac_2d_transfer`) of the `axi_dmac` DMA controller
  IP core by Analog Devices, Inc. (author: Lars-Peter Clausen).
- **Copy analyzed:** the copy redistributed in the Ettus Research USRP FPGA
  repository, <https://github.com/EttusResearch/fpga>, commit
  `3de8954aa6c49aede0ddcf2d21c7844c01f5663d` (branch `UHD-3.14`), directory
  `usrp3/lib/vivado_ipi/axi_dmac/`. Both files are byte-identical to the
  `hdl_2016_r2` release branch of the Analog Devices HDL library,
  <https://github.com/analogdevicesinc/hdl> (directory `library/axi_dmac/`).
- **Copyright notice:** "Copyright 2013(c) Analog Devices, Inc."
- **License of the analyzed copy:** the Analog Devices BSD-style license in the
  file headers, quoted below, including its condition that use of the software
  "must be run on or directly connected to an Analog Devices Inc. component".
  The Ettus Research repository licenses the code written by Ettus Research
  under LGPLv3 and states that it "also contains code from other sources,
  which is marked appropriately and may be licensed differently"; these two
  files are marked with the Analog Devices license.
- **Later upstream revisions:** from the `hdl_2017_r1` release branch onward,
  Analog Devices offers these files under the GNU General Public License,
  version 2 (<https://www.gnu.org/licenses/old-licenses/gpl-2.0.html>), or the
  ADI BSD license
  (<https://github.com/analogdevicesinc/hdl/blob/main/LICENSE_ADIBSD>).

License text from the headers of the analyzed files:

```text
Copyright 2013(c) Analog Devices, Inc.

All rights reserved.

Redistribution and use in source and binary forms, with or without modification,
are permitted provided that the following conditions are met:
    - Redistributions of source code must retain the above copyright
      notice, this list of conditions and the following disclaimer.
    - Redistributions in binary form must reproduce the above copyright
      notice, this list of conditions and the following disclaimer in
      the documentation and/or other materials provided with the
      distribution.
    - Neither the name of Analog Devices, Inc. nor the names of its
      contributors may be used to endorse or promote products derived
      from this software without specific prior written permission.
    - The use of this software may or may not infringe the patent rights
      of one or more patent holders.  This license does not release you
      from the requirement that you obtain separate licenses from these
      patent holders to use this software.
    - Use of the software either in source or binary form, must be run
      on or directly connected to an Analog Devices Inc. component.

THIS SOFTWARE IS PROVIDED BY ANALOG DEVICES "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
INCLUDING, BUT NOT LIMITED TO, NON-INFRINGEMENT, MERCHANTABILITY AND FITNESS FOR A
PARTICULAR PURPOSE ARE DISCLAIMED.

IN NO EVENT SHALL ANALOG DEVICES BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, INTELLECTUAL PROPERTY
RIGHTS, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR
BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT,
STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF
THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```
