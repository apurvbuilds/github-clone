#!/bin/sh
# Create the local demo user, token, and repositories. Safe to run again.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname "$0")/../gitea" && pwd)
cd "$ROOT"
GITEA=${GITEA:-./gitea}
USER_NAME=demo
USER_EMAIL=demo@localhost
USER_PASS=demo-pass
TOKEN_NAME=agent-watch
TOKEN_VALUE=0123456789abcdef0123456789abcdef01234567
SCOPES='write:user,write:repository,write:issue,read:commitstatus'
REPOS='payments billing'
API=http://127.0.0.1:3000/api/v1

if [ ! -x "$GITEA" ]; then
  echo "Build Gitea first: make build" >&2
  exit 1
fi

if ! "$GITEA" admin user list 2>/dev/null | awk 'NR>1 {print $2}' | grep -qx "$USER_NAME"; then
  "$GITEA" admin user create \
    --username "$USER_NAME" \
    --password "$USER_PASS" \
    --email "$USER_EMAIL" \
    --must-change-password=false
fi

python3 - "$TOKEN_VALUE" "$USER_NAME" "$TOKEN_NAME" "$SCOPES" <<'PY'
import hashlib, sqlite3, sys, time
from pathlib import Path
token, username, name, scopes = sys.argv[1:]
db = Path("data/gitea.db")
if not db.exists():
    sys.exit("data/gitea.db is missing. Start Gitea once before seeding.")
con = sqlite3.connect(db)
uid = con.execute("select id from user where lower_name=?", (username,)).fetchone()
if uid is None:
    sys.exit(f"user {username} was not created")
uid = uid[0]
digest = hashlib.sha256(token.encode()).hexdigest()
row = con.execute("select token_hash, scope from access_token where uid=? and name=?", (uid, name)).fetchone()
now = int(time.time())
if row is None:
    con.execute(
        "insert into access_token (uid, name, token_hash, token_salt, token_last_eight, scope, created_unix, updated_unix) values (?,?,?,?,?,?,?,?)",
        (uid, name, digest, "", token[-8:], scopes, now, now),
    )
elif row[0] != digest or row[1] != scopes:
    con.execute(
        "update access_token set token_hash=?, token_salt='', token_last_eight=?, scope=?, updated_unix=? where uid=? and name=?",
        (digest, token[-8:], scopes, now, uid, name),
    )
con.commit()
PY

ENV_FILE="$ROOT/../.env.local"
if [ ! -f "$ENV_FILE" ] || ! grep -q '^GITEA_TOKEN=.\+' "$ENV_FILE"; then
  cat > "$ENV_FILE" <<EOF
GITEA_URL=http://127.0.0.1:3000
GITEA_TOKEN=$TOKEN_VALUE
EOF
fi

# Repositories need the web process. Skip quietly when it is not up yet.
if curl -fsS "$API/version" >/dev/null 2>&1; then
  for repo in $REPOS; do
    code=$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: token $TOKEN_VALUE" "$API/repos/$USER_NAME/$repo")
    if [ "$code" = "404" ]; then
      curl -fsS -H "Authorization: token $TOKEN_VALUE" -H 'Content-Type: application/json' \
        -d "{\"name\":\"$repo\",\"private\":false,\"auto_init\":true,\"default_branch\":\"main\",\"description\":\"Demo repository for agent watches\"}" \
        "$API/user/repos" >/dev/null
    fi
  done
  # A pull request needs a second branch. Create it once so the UI has something to edit.
  if ! curl -fsS -H "Authorization: token $TOKEN_VALUE" "$API/repos/$USER_NAME/payments/pulls?state=all" | grep -q '"number"'; then
    curl -fsS -H "Authorization: token $TOKEN_VALUE" -H 'Content-Type: application/json' \
      -d '{"new_branch_name":"retry-limit","old_branch_name":"main"}' \
      "$API/repos/$USER_NAME/payments/branches" >/dev/null
    curl -fsS -H "Authorization: token $TOKEN_VALUE" -H 'Content-Type: application/json' \
      -d '{"title":"Honor the configured retry limit","head":"retry-limit","base":"main","body":"Edit this pull request, then ask an agent to watch the repository."}' \
      "$API/repos/$USER_NAME/payments/pulls" >/dev/null
    curl -fsS -H "Authorization: token $TOKEN_VALUE" -H 'Content-Type: application/json' \
      -d '{"title":"Retry count is unclear","body":"Edit this issue after the watch is listening."}' \
      "$API/repos/$USER_NAME/payments/issues" >/dev/null
  fi
fi

echo "Signed-in user: $USER_NAME / $USER_PASS"
echo "Repositories: $USER_NAME/payments and $USER_NAME/billing"
echo "Token written to .env.local when that file had no token."
