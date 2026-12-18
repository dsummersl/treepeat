Configuration is read from a file named settings.toml in the project root.
Every option has a sensible default, so an empty file is perfectly valid and
most teams only override a handful of values. Options set on the command line
always take precedence over the file, which makes it easy to experiment with a
different threshold without editing anything. Unknown keys are reported as
warnings rather than errors so that older versions keep working.
