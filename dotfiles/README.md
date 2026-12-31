# Reviewed configuration

Place portable files under their home-relative paths here. For example, a reviewed TextMate bundle belongs in `Library/Application Support/TextMate/Bundles/`. The restore stage reads the paths in `MANAGED_PATHS` or the explicit `--path` arguments.

This checkout starts with the list of managed paths from the old installer. Add the actual files here after reviewing your shell startup commands, Git includes, and TextMate bundles for secrets and device-specific settings. Keep SSH keys, personal Git identities, work configuration and live credentials in private storage. The restore stage can use the encrypted migration snapshot for those files.
