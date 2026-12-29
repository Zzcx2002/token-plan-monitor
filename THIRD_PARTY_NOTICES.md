# Third-party notices

## Upstream Reference Index

Both upstream projects below are **protocol and behavior references only**: their source code is not linked, vendored, or executed at runtime, and this application never reads or modifies CC Switch or Bailian CLI configuration files or databases.

| Upstream project | Repository | Pinned revision | Upstream source paths referenced | License |
| --- | --- | --- | --- | --- |
| CC Switch | https://github.com/farion1231/cc-switch | `ef7b77dee255e2c3b9a594de454eae21476ca687` | `src-tauri/src/services/coding_plan.rs` (Volcengine signing rules, quota response parsing, test fixtures) | MIT (Copyright (c) 2025 Jason Young) |
| Alibaba Cloud Model Studio CLI (Bailian CLI) | https://github.com/modelstudioai/cli | `fa8330c27862635f7d769c5488c33a06a47063d5` | `packages/core/src/client/acs.ts`, `packages/core/src/console/gateway.ts`, `packages/core/src/console/models.ts`, `packages/commands/src/commands/usage/`, `packages/commands/src/commands/config/agent/writers/` | Apache License 2.0 |

Full license texts and attribution details are reproduced in the two sections below.

## CC Switch

The Volcengine signing rules, response parsing behavior, and test fixtures in this
project are adapted from [farion1231/cc-switch](https://github.com/farion1231/cc-switch),
specifically `src-tauri/src/services/coding_plan.rs` at revision
`ef7b77dee255e2c3b9a594de454eae21476ca687`.

MIT License

Copyright (c) 2025 Jason Young

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

## Alibaba Cloud Bailian CLI

The Alibaba Cloud ACS3-HMAC-SHA256 signing rules, the Bailian console gateway
protocol, the Token Plan / Coding Plan quota response parsing behavior, the
Claude Code `settings.json` write semantics (JSONC reading, timestamped backup,
merge-only env patching, `/compatible-mode` → `/apps/anthropic` rewrite) and the
related test fixtures in this project are adapted from
[modelstudioai/cli](https://github.com/modelstudioai/cli), specifically
`packages/core/src/client/acs.ts`, `packages/core/src/console/gateway.ts`,
`packages/core/src/console/models.ts`, `packages/commands/src/commands/usage/`
and `packages/commands/src/commands/config/agent/writers/` at revision
`fa8330c27862635f7d769c5488c33a06a47063d5`.

This project deliberately diverges from that reference in two places, both
safer: a malformed settings file aborts the write instead of being replaced by
an empty document, and only the tier variable that the current top-level `model`
alias resolves through is rewritten, so a hand-tuned per-tier model split is
preserved.

Apache License, Version 2.0, January 2004, http://www.apache.org/licenses/


                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS

## Standalone macOS runtime

The macOS application also redistributes the following components. Their
copyright and license texts are included unmodified in the `licenses/`
directory, which is shipped inside the signed application under
`Contents/Resources/licenses/`.

- Python 3.13.9 (`Python-3.13.9.txt`).
- Certifi 2026.10.23, including the Mozilla CA bundle attribution and MPL 2.0
  notice (`Certifi-2026.10.23.txt`). The upstream CA source is identified in
  that notice; the unmodified bundle is shipped as `certifi/cacert.pem`.
- Requests 2.34.2, Charset Normalizer 3.5.2, IDNA 3.20, and urllib3 2.8.0.
- Keyring 25.7.0, Jaraco Classes 3.4.0, Jaraco Context 6.1.2, Jaraco
  Functools 4.6.0, More Itertools 11.2.1, and Packaging 26.3.
- Pillow 12.3.0 (`Pillow-12.3.0-and-native-libraries.txt`). This upstream
  notice also covers the bundled Brotli, FreeType, HarfBuzz, JPEG, LCMS2,
  XZ/liblzma, OpenJPEG, libpng, libtiff, Xau, and XCB library notices.
- PyObjC Core, Cocoa, Quartz, and UserNotifications 12.2.2, which share
  `PyObjC-12.2.2.txt`.
- The py2app 0.28.10 application bootstrap (`Py2app-0.28.10-runtime.txt`).
- OpenSSL 3.0.18 (`OpenSSL-3.0.18.txt`, Apache License 2.0), from
  <https://github.com/openssl/openssl/blob/openssl-3.0.18/LICENSE.txt>.
- zlib-ng 2.3.3 in zlib-compatible mode (`ZlibNG-2.3.3.md`), from
  <https://github.com/zlib-ng/zlib-ng/blob/2.3.3/LICENSE.md>.

## Standalone Windows runtime

### Native Rust runtime (Windows v0.4.0+)

Starting with `v0.4.0`, the zipped Windows application
(`TokenPlanMonitor-0.4.0-win64.zip`) ships strictly three files at the top
level of the unzipped folder: `TokenPlanMonitor.exe`, `LICENSE`, and this
`THIRD_PARTY_NOTICES.md`. The executable is built for
`x86_64-pc-windows-msvc` with static CRT linking (`+crt-static`) and links
only standard Windows OS DLLs. It does **not** bundle Python, Tcl/Tk, `pystray`
(LGPL), PyInstaller, OpenSSL, `zlib`, `libffi`, `VCRUNTIME140.dll`, or the
legacy Python `licenses/` directory.

The direct Rust crates statically incorporated into `TokenPlanMonitor.exe`
(versions and SPDX licenses verified against `rust/Cargo.toml`,
`rust/Cargo.lock`, and crate manifests) are:

- `tiny-skia` `0.11.4` (`BSD-3-Clause`) — 2D software vector renderer.
- `rusqlite` `0.32.1` (`MIT`) with bundled SQLite via `libsqlite3-sys` `0.30.1`
  (`MIT`; SQLite `3.46.0`, Public Domain).
- `tokio` `1.55.0` (`MIT`) — async runtime.
- `hyper` `1.13.1` (`MIT`), `hyper-util` `0.1.22` (`MIT`), `http` `1.6.0`
  (`MIT OR Apache-2.0`), `http-body-util` `0.1.5` (`MIT`), and `bytes` `1.12.2`
  (`MIT`).
- `serde` `1.0.230` (`MIT OR Apache-2.0`) and `serde_json` `1.0.157`
  (`MIT OR Apache-2.0`).
- `chrono` `0.4.46` (`MIT OR Apache-2.0`).
- `png` `0.17.16` (`MIT OR Apache-2.0`).
- `sha2` `0.10.9` (`MIT OR Apache-2.0`).
- `thiserror` `2.0.21` (`MIT OR Apache-2.0`).
- `toml` `0.8.23` (`MIT OR Apache-2.0`).
- `uuid` `1.29.3` (`Apache-2.0 OR MIT`).
- `native-tls` `0.2.18` (`MIT OR Apache-2.0`, backed by Windows SChannel via
  `schannel` `0.1.31`, `MIT`) and `tokio-native-tls` `0.3.1` (`MIT`).
- `windows-sys` `0.59.0` (direct) and `0.61.2` (transitive) (`MIT OR Apache-2.0`).
- `rust_decimal` `1.43.0` (`MIT`).

Protocol references and embedded brand artwork are covered in this file under
`CC Switch` (`MIT`, protocol reference only), `Alibaba Cloud Bailian CLI`
(`Apache-2.0`, protocol reference only), and `LobeHub Icons` (`MIT`, embedded
brand icons).

### Legacy Python runtime (Windows v0.3.0 and earlier / Python source builds; see also macOS above)

Historical Windows Python/PyInstaller builds (`TokenPlanMonitor-0.3.0-win64.zip`
and earlier, plus Python source installs) redistribute the runtime components
below; those builds include unmodified license texts in a `licenses/` folder
next to `TokenPlanMonitor.exe`. The native Rust `v0.4.0` Windows ZIP does
**not** contain any of these components or the `licenses/` folder.

- Python 3.13.13 (`Python-3.13.13.txt`, PSF License), including the standard
  library and the Tcl/Tk-backed `tkinter` extension.
- Tcl/Tk 8.6.15, the GUI runtime behind `tkinter` (`Tcl-8.6.15.txt`,
  `Tk-8.6.15.txt`).
- Pillow 12.3.0 (`Pillow-12.3.0-and-native-libraries.txt`). This upstream
  notice also covers the bundled Brotli, FreeType, HarfBuzz, JPEG, LCMS2,
  XZ/liblzma, OpenJPEG, libpng, and libtiff library notices.
- pystray 0.19.5, the system-tray backend, licensed under the GNU LGPL v3 or
  later (`Pystray-0.19.5-LGPL.txt`, with the referenced GPL v3 text in
  `Pystray-0.19.5-GPL.txt`). It runs as an unmodified dynamic dependency; the
  application source is not part of the pystray work.
- six 1.17.0 (`Six-1.17.0.txt`, MIT) and pywin32-ctypes 0.2.3
  (`PyWin32-CTypes-0.2.3.txt`, BSD-3-Clause), pulled in by pystray.
- Keyring 25.7.0 (`Keyring-25.7.0.txt`), Jaraco Classes 3.4.0, Jaraco Context
  6.1.2, Jaraco Functools 4.6.0, More Itertools 11.2.1, and Packaging 26.3.
  The license texts are the same files listed in the macOS section above;
  keyring's optional CLI helpers (Pygments, Pluggy) are not bundled because the
  application only uses its credential-store API.
- Requests 2.34.2, urllib3 2.8.0, Charset Normalizer 3.5.2, and IDNA 3.20,
  under the license files listed in the macOS section above.
- Certifi 2026.10.23, including the Mozilla CA bundle attribution and MPL 2.0
  notice (`Certifi-2026.10.23.txt`); the unmodified bundle is shipped as
  `certifi/cacert.pem` inside the application.
- The PyInstaller 6.22.3 bootloader embedded in `TokenPlanMonitor.exe`
  (`PyInstaller-6.22.3.txt`, GPL v2 or later with the Bootloader Exception that
  permits distributing the embedded bootloader without restriction).
- OpenSSL 3.0.19 (`OpenSSL-3.0.19.txt`, Apache License 2.0), zlib 1.3.1
  (`Zlib-1.3.1.txt`, zlib license), and libffi 3.4.6 (`LibFFI-3.4.6.txt`,
  MIT), shipped as shared libraries inside the application folder.
- The Visual C++ Redistributable runtime DLLs (`VCRUNTIME140.dll`,
  `VCRUNTIME140_1.dll`) are Microsoft components distributed under the
  Microsoft Software License Terms that accompany the python.org Windows
  runtime. OS Universal C Runtime binaries (`ucrtbase.dll`, `api-ms-win-*.dll`)
  are intentionally excluded from the bundle.

Only runtime components present in the legacy Python application are listed
above; build- and test-only tools (PyInstaller's analysis dependencies such as
altgraph and pefile, and the pytest toolchain) are not included in the zip and
are not listed merely because they appear in the build environment.

## LobeHub Icons

The official brand, model, agent, and platform icons under `assets/brand_icons/`
and `site/src/data/brandIcons.ts` (as well as the Apple, Windows, and GitHub
icons in `site/src/components/Icon.astro`) are derived from
[lobehub/lobe-icons](https://github.com/lobehub/lobe-icons)
(`@lobehub/icons-static-svg@1.107.0`). All third-party brand trademarks and
logos remain the property of their respective owners.

MIT License

Copyright (c) 2024 LobeHub

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
