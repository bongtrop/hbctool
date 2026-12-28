# hbctool 

[![Python 3.x](https://img.shields.io/badge/python-3.x-yellow.svg)](https://python.org) [![PyPI version](https://badge.fury.io/py/hbctool.svg)](https://badge.fury.io/py/hbctool) [![Software License](https://img.shields.io/badge/license-MIT-brightgreen.svg)](/LICENSE)

A command-line interface for disassembling and assembling the Hermes Bytecode.

Since the React Native team created their own JavaScript engine (named Hermes) for running the React Native application, the JavaScript source code is often compiled to the Hermes bytecode. In the penetration test project, I found that some React Native applications have already been migrated to the Hermes engine. It is really head for me to analyze or patch those applications. Therefore, I created hbctool for helping any pentester to test the Hermes bytecode.

> [Hermes](https://hermesengine.dev/) is an open-source JavaScript engine optimized for running React Native apps on Android. For many apps, enabling Hermes will result in improved start-up time, decreased memory usage, and smaller app size. At this time Hermes is an opt-in React Native feature, and this guide explains how to enable it.

Special thanks to [ErbaZZ](https://github.com/ErbaZZ) and [Jusmistic](https://github.com/Jusmistic) for helping me research and develop this tool.

For more information, please visit:

[https://suam.wtf/posts/react-native-application-static-analysis-en/](https://suam.wtf/posts/react-native-application-static-analysis-en/)

## Screenshot

![hbctool Example](/image/hbctool_example.gif)

This video with MP4 format can be found at [/image/hbctool_example.mp4](/image/hbctool_example.mp4).

## Installation

To install hbctool, simply use pip:

```
pip install hbctool
```

## Usage

Please run `hbctool --help` to show the usage.

```
hbctool --help   
A command-line interface for disassembling and assembling
the Hermes Bytecode.

Usage:
    hbctool disasm <HBC_FILE> <HASM_PATH>
    hbctool asm <HASM_PATH> <HBC_FILE>
    hbctool --help
    hbctool --version

Operation:
    disasm              Disassemble Hermes Bytecode
    asm                 Assemble Hermes Bytecode

Args:
    HBC_FILE            Target HBC file
    HASM_PATH           Target HASM directory path

Options:
    --version           Show hbctool version
    --help              Show hbctool help manual

Examples:
    hbctool disasm index.android.bundle test_hasm
    hbctool asm test_hasm index.android.bundle
```

> For Android, the HBC file normally locates at `assets` directory with `index.android.bundle` filename.

## Support

hbctool supports Hermes Bytecode versions 51 and 58 to 100.

| Status | Versions |
|---|---|
| Tested against the official Hermes compiler | 59, 60, 62, 71, 74, 76, 83, 84, 85, 89, 90, 94, 96, 98, 99 |
| Generated from the Hermes source, untested | 51, 58, 61, 63 to 70, 72, 73, 75, 77 to 82, 86 to 88, 91 to 93, 95, 97, 100 |

hbctool prints a warning when it uses an untested version. Version 100 has no Hermes release yet, so its format may still change.

Hermes sometimes changes the format during development without changing the version number. hbctool follows the released format, so a file from a development build may fail with an error.

### My version is not supported yet

Generate the missing definition from the Hermes source, then run hbctool again:

```
python -m hbctool.update_definitions
```

This needs git and access to GitHub, and it writes into the installed hbctool package. If Hermes has added something the script does not recognize, it names the problem and skips that version.

The [guide to adding a version](/docs/new-version.md) covers each step, including how to test the result and fix what the script reports.

### Limits when editing

- **Length:** an edited string or function can be shorter than the original, but not longer. Text in a string with `isUTF16` set is written as hex.
- **Shared strings:** Hermes stores overlapping strings once, so an edit to `hello` can also change `hello world`. hbctool lists the other strings that changed, and stops if two edits conflict.
- **Shared functions:** Hermes also stores identical functions once. An edit to one changes the others, and hbctool lists them.
- **Property names:** hbctool does not update the stored hash of an identifier. If you rename a property, code that builds its name at runtime may not find it.

### Upgrading from 0.1.5

- Disassemble version 84 and 85 files again. Older releases misread their headers, and used the wrong instructions for version 84.
- `hbctool.hbc.HBC` replaces the per-version classes such as `hbctool.hbc.hbc85.HBC85`.

## Contribution

Feel free to create an issue or submit the merge request. Anyway you want to contribute this project. I'm very happy about it.

However, please run the unit test before submitting the pull request.

```
python -m unittest discover -t . -s tests
```

To add a new Hermes version, follow the [guide](/docs/new-version.md#contribute-a-new-version).

I use poetry to build this tool. To build it yourself, simply execute:

1. `poetry install`
2. `poetry build`
3. `pip install --force-reinstall dist/hbctool-<VERSION>-py3-none-any.whl`

## Next Step

- Support overflow patching
- Do all TODO, NOTE, FIXME in source code
