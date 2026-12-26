# pyzule-rw / cyan

a rewrite of [pyzule](https://github.com/asdfzxcvbn/pyzule) that doesn't (completely) suck !!

wouldn't a go rewrite be really cool? (or in rust or something, adding features to this makes me realize PYTHONM FUCKING SUCKS SOMEONE PLEASE REWRITE IN LIKE ANY COMPILED AND STATICALLY TYPED LANGUAGE PLEASE!!!!!!!

this is a customized fork of [b1atant/blunt-rw](https://github.com/b1atant/blunt-rw), based on its v1.4.6 plus the two plist fixes that came after it

## what's different from the original

### flags

run `cyan --help` or `cgen --help` for the full list. every option now has a long name too, like `--file`, `--name` and `--bundle-id`

| flag | original | this fork |
| --- | --- | --- |
| `-V`, `--app-version` | was `-v` | changes the app version |
| `-r`, `--enable-promotion` | not available | enables ProMotion (120Hz) |
| `-x`, `--entitlements` | merges into the existing entitlements | replaces them completely |
| `-d`, `--enable-documents` | turns on file sharing and the document browser | also lets documents be opened in place |
| `-w`, `--no-watch` | removes the watch app | also removes `Settings-Watch.bundle` |
| `-a`, `--inject-all` | extensions load the dylibs from the main app | each extension gets its own copy in its `Frameworks` folder |

### injecting and packaging

- a tweak that's already linked isn't linked a second time, so you can run cyan again on an IPA it already patched
- a tweak you update stays where the app already loads it from, even if you add or drop `-p`
- two `-f` items with the same name are an error, and so is an `-x` that can't be applied
- giving an option that takes a value twice is an error, instead of the last one silently winning
- the new IPA is built next to the output and swapped in at the end, so a failed run keeps the old file
- temporary entitlements files no longer end up inside the app
- fakesigning and thinning run in parallel
- the bundled Orion.framework is a newer build for arm64 and arm64e, and needs iOS 15.0 or later (it was arm64 only, iOS 12.2 or later)

### output

- colored status marks, and a list of what was removed or thinned
- the warning mark is a [Nerd Fonts](https://www.nerdfonts.com) icon, so it may show as an empty box in other fonts
- set `NO_COLOR=1` to turn colors off, or `FORCE_COLOR=1` to keep them when piping

### if you're coming from the original

- `.cyan` files made by the original `cgen` still work
- a `.cyan` file can only set the options `cgen` writes, anything else in it is refused
- without `-o`, cyan asks before overwriting the input file. pass `--overwrite` to skip the question, like in scripts

## features

the original has a [recommended flags](https://github.com/b1atant/blunt-rw/wiki/recommended-flags) page, but it's written for the original, so check it against the table above

- generate and use shareable .cyan files to configure IPAs!
- inject deb, dylib, framework, bundle, and appex files/folders
- automatically fix dependencies on CydiaSubstrate **(cyan uses [ElleKit](https://github.com/evelyneee/ellekit/)!)**, Cephei*, and Orion
- copy any unknown file/folder types to app root
- change app name, version, bundle id, and minimum os version
- enable ProMotion (120Hz)
- remove UISupportedDevices
- remove watch app
- change the app icon
- fakesign the output ipa/tipa/app
- merge a plist into the app's existing Info.plist
- replace the main executable's entitlements with your own
- thin all binaries to arm64, it can LARGELY reduce app size sometimes!
- remove all app extensions (or just encrypted ones!)
- inject dylibs into app extensions too

## install instructions

cyan supports **linux, macOS, WSL, and jailbroken iOS!** all either x86_64 or arm64/aarch64 !!

first, make sure you have [ar](https://command-not-found.com/ar) and [tar](https://command-not-found.com/tar) installed

also obviously install python, version 3.9 or greater is required

the `zip` and `unzip` commands are *optional* dependencies, they may [fix issues when extracting certain IPAs with chinese characters](https://github.com/b1atant/blunt-rw/wiki/file-does-not-exist-(executable)-%3F), etc

<details>
<summary><b>linux/WSL/macOS instructions</b></summary>
<br/>
<ol>
  <li>install <a href="https://github.com/pypa/pipx?tab=readme-ov-file#install-pipx">pipx</a></li>
  <li>install OR update cyan: <code>pipx install --force https://github.com/royerlraph79/cyan/archive/main.zip</code></li>
  <li><b>if you want to inject dylibs ON AARCH64 LINUX</b>: <code>pipx inject cyan lief</code></li>
  <li><b>if you want to change app icons (iOS NOT supported)</b>: <code>pipx inject cyan Pillow</code></li>
</ol>
</details>

<details>
<summary><b>jailbroken iOS instructions / automated environment (github workflow, etc)</b></summary>
<br/>
<ol>
  <li>install OR update cyan: <code>pip install --force-reinstall https://github.com/royerlraph79/cyan/archive/main.zip</code></li>
</ol>
</details>

## making cyan files

cyan comes bundled with the `cgen` command, which lets you generate `.cyan` files to pass to `-z`/`--cyan` !

## acknowledgements

- [b1atant](https://github.com/b1atant) for [blunt-rw](https://github.com/b1atant/blunt-rw), which this is a fork of
- [Al4ise](https://github.com/Al4ise) for the original [Azule](https://github.com/Al4ise/Azule)
- [lief-project](https://github.com/lief-project) for [LIEF](https://github.com/lief-project/LIEF)
- [tyilo](https://github.com/tyilo) for [insert_dylib](https://github.com/tyilo/insert_dylib/) (macOS/iOS)
- [LeanVel](https://github.com/LeanVel) for [insert_dylib](https://github.com/LeanVel/insert_dylib) (linux)

