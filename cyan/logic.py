import os
import sys
import shutil
from argparse import ArgumentParser
from tempfile import TemporaryDirectory

from cyan import tbhutils, tbhtypes
from cyan.colors import OK, WARN, ERR, STEP, val


def main(parser: ArgumentParser) -> None:
    args = parser.parse_args()
    args.i = os.path.normpath(args.input)

    if args.output is not None:
        args.o = os.path.normpath(args.output)
        if not args.o.endswith((".app", ".ipa", ".tipa")):
            print(f"{WARN} Output extension not recognized → defaulting to {val('.ipa')}")
            args.o += ".ipa"
    else:
        args.o = args.i

    err = tbhutils.validate_inputs(args)
    if err is not None:
        parser.error(err)

    is_input_ipa = args.i.endswith((".ipa", ".tipa"))
    is_output_ipa = args.o.endswith((".ipa", ".tipa"))

    with TemporaryDirectory() as tmpdir, tbhtypes.LeavingCM():
        app_path = tbhutils.get_app(args.i, tmpdir, is_input_ipa)
        try:
            app = tbhtypes.AppBundle(app_path)
        except (RuntimeError, FileNotFoundError) as e:
            sys.exit(str(e))

        if app.executable.is_encrypted():
            if args.ignore_encrypted:
                print(f"{WARN} Main binary is encrypted → ignoring")
            else:
                sys.exit(f"{ERR} Main binary is encrypted → aborting")

        if args.cyan:
            tbhutils.parse_cyans(vars(args), tmpdir)

        if args.remove_extensions:
            app.remove_all_extensions()
        elif args.remove_encrypted:
            app.remove_encrypted_extensions()

        if args.file:
            app.inject_all_extensions(args.file, tmpdir, args.inject_to_path, args.inject_all)
        if args.name:
            app.plist.change_name(args.name)
        if args.version:
            app.plist.change_version(args.version)
        if args.bundle_id:
            app.plist.change_bundle_id(args.bundle_id)
        if args.min_os:
            app.plist.change_minimum_version(args.min_os)
        if args.icon:
            app.change_icon(args.icon, tmpdir)
        if args.plist:
            app.plist.merge_plist(args.plist)
        if args.entitlements:
            app.executable.replace_entitlements(args.entitlements)

        if args.remove_supported_devices:
            app.plist.remove_uisd()
        if args.no_watch:
            app.remove_watch_apps()
        if args.enable_documents:
            app.plist.enable_documents()
        if args.enable_promotion:
            app.plist.enable_promotion()
        if args.fakesign:
            app.fakesign_all()
        if args.thin:
            app.thin_all()

        if "/" in args.o:
            os.makedirs(os.path.dirname(args.o), exist_ok=True)

        if is_output_ipa:
            print(f"{STEP} Generating IPA (compression level {val(args.compress)})...")
            tbhutils.make_ipa(tmpdir, os.path.realpath(args.o), args.compress)
            print(f"{OK} Generated IPA → {val(args.o)}")
        else:
            if os.path.isdir(args.o):
                shutil.rmtree(args.o)

            shutil.move(app.path, args.o)
            print(f"{OK} Generated app → {val(args.o)}")