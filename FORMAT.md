# Unraid App Chronicle index format, version 3

One JSON document, served as `index.json.gz` (gzip) and `index.json`. Rebuilt once a day.

```json
{
  "format": 3,
  "generated": 1794050000,
  "feed_updated": 1794040000,
  "apps": { "https://raw.githubusercontent.com/owner/repo/main/app.xml#Owner's Repository": {
      "kind": "container", "name": "app", "template_url": "https://raw.githubusercontent.com/owner/repo/main/app.xml",
      "github": "owner/repo", "ca_repo": "Owner's Repository", "repository": "owner/app:latest",
      "registry": "https://hub.docker.com/r/owner/app", "support": "https://...", "project": "https://...",
      "flags": ["Deprecated"], "first_seen": 1600000000, "last_seen": 1794040000,
      "removed": true, "moved_from": ["...earlier key..."] } },
  "repos": { "owner/repo": { "branch": "full commit sha of the branch head that was indexed" } },
  "sets":  { "3f2a9c01be": ["path:/config", "port:8080/tcp", "variable:PUID"] },
  "secrets": { "9c0e5d17aa": {"m": ["variable:PASSWORD"], "s": ["variable:API_KEY", "variable:PASSWORD"], "x": ["extraparams:env:X_TOKEN"]} },
  "files": { "owner/repo/branch/path/to/template.xml": [[1700000000, "a1b2c3d", "3f2a9c01be", "9c0e5d17aa"], ...] }
}
```

- `format`: changes only when a reader written for an older value would misread the file. Readers
  must refuse a value they do not know.
- `generated`, `feed_updated`: Unix seconds. `feed_updated` is the feed's own `last_updated_timestamp`.
- `apps` (format 3): every container app and plugin the feed has listed since the index started,
  including ones that are no longer in it, with their last known references. Entries without an
  address (language packs) are not included.
  - `kind`: `container` or `plugin`.
  - The key is the app's address, `#`, and the name of the Community Applications repository that
    lists it (`Repo`). The address is `PluginURL` for a plugin, else `TemplateURL`, else
    `caTemplateURL`. The same file can be listed by two repositories, so the address alone is not
    unique.
  - Containers: `name`, `template_url`, `repository` (the image), `registry`, `support`, `project` and
    `ca_repo`, from the feed's `Name`, the address, `Repository`, `Registry`, `Support`, `Project` and
    `Repo`, as last seen.
  - Plugins: `name`, `plugin_url`, `template_url`, `author`, `support`, `project`, `ca_repo`, `min_ver`,
    `max_ver` and `version`, from `Name`, `PluginURL`, `TemplateURL`, `PluginAuthor` (else `Author`), `Support`,
    `Project`, `Repo`, `MinVer`, `MaxVer` and `pluginVersion`. Plugins have no `files` history.
  - `version` (plugins): the version the feed read from the .plg. When the feed could not read one, the
    last known version stays. `version_since`: the `feed_updated` of the first build that saw this
    version, or of the backdated feed that first showed it; 1606999352 (2020-12-03, the first feed)
    means that day or earlier. Absent when unknown.
  - `pushed` (containers): when the image last got an update, as the feed gives it. Absent when unknown.
    For an image on another registry than Docker Hub, such as ghcr.io, it can be the date of a Docker Hub
    repository of the same name (https://github.com/unraid/community.applications/issues/230).
  - Readers must ignore members they do not know: `version`, `version_since` and `pushed` were added
    without a new format number.
  - `github`: the `owner/repo` of a GitHub address, empty for other hosts.
  - `flags`: which of `Deprecated`, `Blacklist`, `ModeratorComment` and `Incompatible` the feed sets.
    Only their presence is kept, never the comment text.
  - `first_seen`: the feed's `FirstSeen` when the app was first indexed, else the build time.
    `last_seen`: the `feed_updated` of the last build that listed it.
  - `removed`: present and `true` when the last build did not list the app. Its `files` history is
    kept while its repository exists, and kept as last built when the repository is gone.
  - `moved_from`: earlier keys. When, in one build, an app disappears and another of the same kind
    appears with the same name and the same image without tag (containers) or author (plugins), it is
    one app whose address or listing repository changed; it keeps its `first_seen`.
- `files`: the key is the template address with `https://raw.githubusercontent.com/` removed, exactly
  as the feed spells it. Each entry is `[commit time, short commit sha, set id, secrets id]`, oldest
  first. The secrets id is `null` when the version has no masked or secret-like field. An entry is
  written when the field set or the secrets info changes, so two entries in a row can have the same
  set id. (Format 1 entries had three elements and changed only with the set. Format 3 adds `apps` and changes nothing else.)
- `sets`: field keys, sorted. A key is `type:target`: the Config Type in lower case with any
  `Disabled:` prefix dropped, then the Target. Paths lose a trailing `/` (except `/` itself). Ports are
  `port:target/protocol`, protocol from Mode, `tcp` when empty. A field with no Target is
  `type:name:Name`. Only `Config` elements directly under the root count. The id is the first 10 hex
  digits of SHA-1 over the keys joined with `\n`, so a reader can recompute it from a saved template.
- `secrets` (format 2): field keys only, sorted, never a value.
  - `m`: fields with `Mask="true"` (shown as a password field by Unraid).
  - `s`: Variable and Label fields whose Target or Name looks like it holds a secret. The name is split
    into upper-case words (`FOO_BAR`, `fooBar`, `Foo bar`). It is secret-like when a word is one of
    PASSWORD, PASSWD, PASS, PWD, PASSPHRASE, SECRET(S), TOKEN(S), APIKEY, CREDENTIAL(S), CREDS, OTP, TOTP,
    WEBHOOK, DSN, PSK, PRIVATE; or a word ends in APIKEY, SECRETKEY, PRIVATEKEY, AUTHKEY, ACCESSKEY; or
    KEY follows API, ACCESS, SECRET, PRIVATE, LICENSE, AUTH, ENCRYPTION, CLIENT, APP, MASTER, SESSION,
    JWT, HMAC, WG, WIREGUARD, SHARED, PRODUCT, SERIAL and similar; or the whole name is a database URL
    (DATABASE_URL, CONNECTION_STRING, ...). It is not secret-like when any word describes rather than
    holds the secret: FILE, PATH, DIR, LENGTH, ENABLE(D), DISABLE(D), POLICY, EXPIRY, TTL, TIMEOUT, MIN,
    MAX, MODE, METHOD, HEADER, PUBLIC, PASSIVE, THROUGH, RANDOM, ALLOW, EMPTY, VALIDITY, GENERATE, SKIP
    and so on (MYSQL_RANDOM_ROOT_PASSWORD is a yes/no switch). TYPE, PORT, HOST, USER, USERNAME, NAME and
    TIME do that only after the secret word: TOKEN_NAME is not secret-like, DB_USER_PASSWORD is. A Redis URL
    is not counted: it rarely carries a password.
    The lists are in `build.py`; a change to them is a new build, not a new format.
  - `x`: secret-like keys in the default `ExtraParams` or `PostArgs`: `--password`-style flags
    (`flag:--password`) and `-e NAME=` / `--env NAME=` with a secret-like NAME (`env:NAME`), prefixed with
    the element name in lower case.
  - The id is the first 10 hex digits of SHA-1 over the object as compact JSON with sorted keys.
- Nothing else is kept: no Default, Description or any value.

## Limits and checks

Feed entries and templates are written by third parties, so the build checks every value before it goes
into the index (`LIMITS` and `clean_record()` in `build.py`). What fails is left out and counted: the
counts are in the build log and in `summary.json` (`rejected`). One bad entry never stops a build; a feed
that cannot be read, or an index that would fail these checks, does, and the last published index stays.

- Text (`name`, `ca_repo`, `author`): a string or number; control characters (C0, C1, DEL), zero-width and
  bidi-override characters, line and paragraph separators and lone surrogates are removed; at most 200
  characters. `min_ver`, `max_ver`: at most 32. An app whose name or catalog repository name fails is left out.
- Addresses (`template_url`, `plugin_url`, `registry`, `support`, `project`): `http` or `https` only, with a
  host, no user info, no spaces, quotes, angle brackets, backslashes or control characters, at most 2048
  characters. A link that fails is written as `""`; an app whose own address fails is left out.
- `repository` (containers): letters, digits and `. _ / : @ -`, starting with a letter or digit, at most
  255 characters. A container whose image fails is left out.
- `github` and the template history: only a raw GitHub address with a valid owner (letters, digits and
  `-`, at most 39) and repository (letters, digits and `. _ -`, at most 100), and a path of at most 1024
  characters with no empty, `.` or `..` segment and no backslash, is cloned and indexed.
- Field keys (in `sets` and `secrets`): at most 512 characters and no control character; a template
  version with more than 2000 fields or any key that fails is left out of the history.
- Ids of `sets` and `secrets`: an id is always the id of its content. The id is short (10 hex digits), so two
  different contents can have the same one; the index then keeps the first, and the versions of a later
  repository that point at that id are left out.
- `files`: at most 500 versions per template (the newest are kept); 200000 files and 100000 apps in all.
- `first_seen`, `last_seen`, `feed_updated`: whole Unix seconds, not more than a day ahead. A feed whose
  `last_updated_timestamp` fails is refused.
- A feed over 256 MiB is refused before it is parsed. A feed with less than half the apps the catalog
  lists (once it lists 500 or more) is refused as truncated. One in which more than 30% of the addresses
  have no branch, or more than 1% are a path of the machine that built the feed, is refused as damaged. An
  index over 64 MiB is not published.
- Output: `index.json`, `summary.json` and `changes/*.jsonl` are JSON with every non-ASCII character and
  every `<`, `>` and `&` written as a `\u` escape, so no string in them can act as markup even when a
  reader embeds the JSON in a page. Readers should still escape every value for where they show it.

Only templates the Community Applications feed lists or has listed are indexed. Within a repository,
history before a file was moved is followed only when the feed's address changed with it (`moved_from`).

## Changelog

`changes/YYYY.jsonl` in the repository, also published as `changes/YYYY.jsonl` next to the index: one
JSON object per line, appended by every build that sees a newer feed. The first build is the baseline
and writes none.

```json
{"date": "2026-11-08", "time": 1794040000, "event": "removed", "key": "...", "name": "app", "last_seen": 1793950000}
```

- `event`: `added`, `removed`, `returned` (a removed app is listed again), `changed`, `moved`.
- `kind`, `key`, `name`: as in `apps`. `moved` also has `from`, the earlier key. `added` has the
  `version` of a plugin.
- `changes` (`changed`, `moved`, `returned`): `{field: [old, new]}` for the fields that differ: those of
  `apps`, and these, which are kept in `state/catalog.json` and here but not in the index:
  - `icon` (address), `license` (the name the author gives), `categories` (sorted list), `min_ver` and
    `max_ver` of containers.
  - `marks`: which of `Beta`, `Official`, `LTOfficial`, `CABlacklist` and `Recommended` the feed sets.
  - `privileged`: `true` or `false`. `network`: `bridge`, `host`, `none`, `other` (any other name; the
    name itself is not kept) or empty.
- `date` and `time` are the feed's `last_updated_timestamp` (UTC date).
- A change of `pushed` is not an event. It is in the monthly numbers below.

### Backdated entries

Entries from before the first build come from the public git history of the feed,
https://github.com/Squidly271/AppFeed, read commit by commit. They have two more members:

- `backfilled`: `true`.
- `source`: the full sha of the commit in that repository whose `applicationFeed.json` shows the change.
  `date` and `time` are the commit time.

From the feed of the first build (2026-11-06) on, backdated entries only add the fields that the daily build did not
record yet, plugin versions among them.

A feed that is missing, is not JSON, has no app list, lists less than half of the apps or has damaged
addresses (2025-07-30 to 2025-08-03) is a gap, never a removal. `removed` is written when every feed over
at least a day, and at least two feeds, lack the app; it carries the time of the first of them. Shorter
absences, and field changes taken back within a day, are counted in `history/coverage.json` and not
written; every plugin version is. That file lists the first and last commit read, the number of feeds per
day and every gap with its reason. The daily build adds the days of the feeds it reads.

`history/baseline.json` is the catalog as of the first commit. `history/removed.json` has the last known
record of every app that left the catalog before the first build, in the shape of `apps`.

## Monthly numbers

`metrics/YYYY.json`, also as `.gz`: downloads, stars and the time of the last image update, once a month.

```json
{"format": 1, "months": [["2026-11", 1794040000]], "apps": {"...key...": [[74480, 12, 1793900000]]}}
```

- `months`: the month and the time of the feed the numbers come from (the first good one of the month).
- `apps`: per key one entry per month, in the same order: `[downloads, stars, pushed]`, `null` for a
  number the feed does not have and for a month without the app. For plugins `downloads` is the number of
  installs the feed counts, and the other two are `null`. `pushed` of an image outside Docker Hub: see `apps`.
