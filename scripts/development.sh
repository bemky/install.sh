if (( DRY_RUN )); then
  log "Would check Ruby, Bundler, Node, Python, libvips, and $POSTGRES_FORMULA tools."
  (( ! START_SERVICES )) || log "Would start $POSTGRES_FORMULA, Redis, and Memcached as the current user."
  exit 0
fi
BREW=$(find_brew) || fail "Run ./install.sh applications first"
enable_brew
PG_PREFIX=$("$BREW" --prefix "$POSTGRES_FORMULA") || fail "Check POSTGRES_FORMULA and Brewfile"
ruby_prefix=$("$BREW" --prefix ruby) || fail "Could not locate Homebrew Ruby"
export PATH="$ruby_prefix/bin:$PG_PREFIX/bin:$PATH"
for tool in ruby bundle node python3 vips psql pg_dump pg_restore pg_dumpall; do
  tool_path=$(command -v "$tool") || fail "Missing $tool. Run ./install.sh applications or use your project runtime manager."
  log "$tool_path"
done
if (( START_SERVICES )); then
  [[ -x "$PG_PREFIX/bin/postgres" ]] || fail "Install $POSTGRES_FORMULA before starting services."
  for service in "$POSTGRES_FORMULA" redis memcached; do
    "$BREW" services start "$service" || fail "Could not start $service. Check brew services list and its logs."
  done
else
  log "Use development --start-services when the PostgreSQL major and local service configuration are ready."
fi
