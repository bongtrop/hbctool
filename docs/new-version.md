# Adding a new Hermes bytecode version

hbctool reads each bytecode version from a definition file, `hbctool/hbc/definitions/<version>.json`. A script generates these files from the Hermes source, so you never write one by hand.

- [Use a new version](#use-a-new-version): you have a file that hbctool does not support yet.
- [Contribute a new version](#contribute-a-new-version): you want to add it to hbctool for everyone.
- [When the script reports a problem](#when-the-script-reports-a-problem): Hermes changed something the script does not know.

The examples use version 101. Replace it with yours.

## Use a new version

You need git, access to GitHub, and an hbctool installation you can write to, such as a virtual environment.

1. Run hbctool on your file. The error names the version:

   ```
   $ hbctool disasm index.android.bundle out
   [!] The HBC version (101) is not supported yet. If Hermes has published it, generate the definition with: python -m hbctool.update_definitions
   ```

2. Generate the missing definition, using the same Python environment as hbctool:

   ```
   $ python -m hbctool.update_definitions
   [*] Reading Hermes history from https://github.com/facebook/hermes
   [*] Version 101: added
   [*] Done, 45 versions read
   ```

3. Check that the file survives a round trip before you change anything:

   ```
   hbctool disasm index.android.bundle out
   hbctool asm out rebuilt.bundle
   cmp index.android.bundle rebuilt.bundle
   ```

   No output from `cmp` means the files are identical. On Windows, use `fc /b` instead.

hbctool warns that the version has not been tested. A successful round trip shows that hbctool can rebuild the file, but it does not prove that every instruction name is right. The contributor steps below check that too.

Reinstalling or upgrading hbctool can remove a definition you generated. Run the script again if that happens.

If your version is not in the output, Hermes has not published it on its main branches or in a release tag. The file may come from a modified Hermes.

## Contribute a new version

### 1. Generate the definition

From a clone of this repository:

```
pip install -r requirements.txt
python -m hbctool.update_definitions
git diff --stat
git status --short hbctool/hbc/definitions
```

The script leaves a definition alone when its format has not changed. If an existing version shows up as updated, find out why before you commit it. This is expected for a version that Hermes has not released yet.

### 2. Find an official compiler

A compiler lets the tests compare hbctool with Hermes itself. Hermes compilers are published in these packages:

| Package | Bytecode versions |
|---|---|
| `hermes-engine` | 59 to 84 |
| `react-native` | 85 to 96 |
| `hermes-compiler` | 96 and later |

For recent `hermes-compiler` releases, the digits before the first dot have ended with the bytecode version: `250829098.0.19` produces version 98, and `260318099.0.9` produces version 99.

If no compiler exists yet, skip to step 5 and leave the version untested.

### 3. Build the test fixture

Add the package to `COMPILERS` in `tools/build_fixtures.py`:

```python
    101: ("hermes-compiler", "<RELEASE>"),
```

Then build it on macOS or Linux:

```
python tools/build_fixtures.py 101
```

This downloads the compiler, runs it on `tests/fixtures/sample.js`, and writes `tests/fixtures/101/`. It stops if the compiler produces a different bytecode version.

If the new version adds JavaScript syntax worth covering, add a line to `EXTRAS` in the same script.

### 4. Run the tests

```
python -m unittest discover -t . -s tests
```

At this point only `test_only_versions_with_fixtures_are_marked_tested` should fail. The other fixture tests check that:

- loading and saving the file gives identical bytes
- disassembling and assembling it gives identical bytes
- function names, parameter counts, register counts, and instruction names match the compiler's own output
- an edited string and an edited instruction survive

When only that one test fails, set `"tested": true` in `hbctool/hbc/definitions/101.json` and run the tests again. This is the only edit you should make to a definition by hand.

### 5. Update the README and open a pull request

Add the version to the support table in `README.md`. Commit the definition, the fixture folder, `tools/build_fixtures.py`, and the README.

If you have a real app that uses the version, run the round trip from [Use a new version](#use-a-new-version) on it and mention the result in the pull request. Real apps contain cases the sample does not. Do not commit the app.

## When the script reports a problem

The script skips a version when it finds something it does not recognize, because a guess could produce wrong output without any error. The other versions are still written, and the script exits with code 1:

```
[!] Version 101: BytecodeList.def:120: unknown operand type UInt64
```

If you only want to use the version, open an issue and include that line. To fix it yourself, open the named file in the Hermes source under `include/hermes/BCGen/HBC/`, find what changed, and start here:

| Message | Where to make the change |
|---|---|
| `unknown operand type` | Add the type to `OPERAND_TYPES` in `hbctool/update_definitions.py`, and its size and conversion to `operand_type` in `hbctool/hbc/translator.py` |
| `unknown macro` | If the macro does not define instructions, add it to `IGNORED_MACROS`. If it does, handle it in `parse_opcodes` |
| `unknown section`, `unknown section type`, `layout of ... not found` | Describe the section in `SECTIONS` and `FIELD_TYPES`. If its entries use a new struct, read that struct in `parse_entries`, and add its header to `ENTRY_FILES` if it is declared outside `BytecodeFileFormat.h` |
| `header has no ...` | The header field that counts a section's entries was renamed. Update the section in `SECTIONS` |
| `... has no ...` for a function header, file header, or string entry | A field that hbctool uses by name was renamed or removed. Map the new name to the old one in `hbctool/update_definitions.py` |
| `cannot parse field`, `unknown array size` | Add the type to `UINT_BITS` or the size to `ARRAY_SIZES` |
| `unknown condition` | Part of the format is now optional. Work out which form released builds use before you handle it |
| `offset encoding changed`, `overflowed flag moved`, `alignment changed`, `INVALID_LENGTH changed`, `BytecodeOptions changed` | A rule in the shared reader and writer no longer holds. Change `hbctool/hbc/parser.py` or `hbctool/hbc/hbc.py` as well as the check, and keep older versions working |

Other messages name the problem and the file. Do not remove a check to make the script pass.

Add a test for the change to `tests/test_update_definitions.py`, then run the script again. Every existing definition should stay the same unless your fix was meant to change it.

Two more messages are about your setup:

| Message | Cause |
|---|---|
| `... is not writable` | hbctool is installed in a protected folder. Install it in a virtual environment |
| `Could not read Hermes history` | git is missing, or GitHub cannot be reached |
