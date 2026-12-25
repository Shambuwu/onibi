# Runtime notice provenance
These exact upstream notice texts were included in the tested Onibi 0.1.32
portable archive (main CI run 51842006490, commit af9cafce2115ee7569d0af036d5844c0e0cd88ce).
They are retained locally to avoid release failure when GitHub's raw-content
service is unavailable. Do not silently use them for a different runtime.

- CPython 3.12.10 official documentation: https://github.com/python/cpython/blob/v3.12.10/Doc/license.rst
  SHA-256 341832873fd316a37927e79385093fbbfd40a467428480835fe435a80cadf4e5.
- Tcl notice from the bundled Tcl distribution in the same artifact. Notice
  SHA-256 c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16;
  exact paired Tcl runtime DLL SHA-256 b894e0c9a7d2b56f9f202de5044221cfc0938cbd9ffaca6b6793bba486e28081.

The package also preserves the current installed CPython Windows license and
bundled Tk notice. No runtime/game DLLs are stored in this source directory.
