# Another project

To install the tool you need to have Python 3.11 or newer available on your
system. The recommended approach is to use a virtual environment so that
dependencies do not conflict with other projects you may be working on. Once
the environment is activated, run the installer and verify the version number
printed matches the release notes. If anything goes wrong, consult the
troubleshooting section at the bottom of this document for common fixes.

## Settings

Configuration is read from a file named settings.toml in the project root.
Every option has a sensible default, so an empty file is perfectly valid and
most teams only override a handful of values. Options set on the command line
always take priority over the file, which makes it easy to experiment with a
different threshold without editing anything. Unknown keys are reported as
warnings rather than errors so that older versions keep working.
