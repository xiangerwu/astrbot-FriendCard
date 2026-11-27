# Agent Instructions

## Project scope

- This fork is `astrbot_plugin_friend_card`. It provides daily check-in, friend cards, achievements, and the check-in shop.
- Read `docs/dev/maintenance.md` before editing; use `docs/project/` for current architecture and configuration.
- Keep implementation changes within the requested scope. Do not add speculative features or abstractions.

## Product contracts

- Affection has two explicit modes: local storage or an external provider (currently Favour Ultra). Never silently fall back when the external provider fails.
- `pages/dashboard` is the native AstrBot manager. `checkin/manager_api.py` owns its endpoints; manager schema version 3 adds achievement progress adjustments alongside patron assignments and deduplicated ciallo progress after a SQLite backup. Background drafts must never become purchasable or applied without explicit implementation authorization.
- Paid affection purchases are separate from daily rewards; rice debit and affection credit must commit together and remain idempotent by request ID.
- Check-in rice and affection use configurable minimum and maximum values. Defaults are 50–100 rice and 0.05–0.50 affection. Final rewards, including streak and boost bonuses, stay within those limits; external Favour caps may reduce the actual credit.
- The friend card's baseline canvas is 3080×945, containing two 1500×945 front/back cards with an 80-pixel transparent gap and transparent rounded corners. Clear and ultimate tiers scale the same layout.
- Check-in greetings support local text, Hitokoto, and an AstrBot text model. Backgrounds are bundled or supplied by a local path; there is no online image source or paid background-refresh item.
- Regular users may run check-in, check-in status, and the Discord friend-card menu command. Admin preview requires AstrBot administrator permission. Old theme commands remain disabled; retain balances, ownership, and transaction data.

## Implementation and data

- Keep `main.py` focused on plugin lifecycle, command registration, configuration access, and assembly. Put check-in behavior in `checkin/`.
- Use `StarTools.get_data_dir("astrbot_plugin_friend_card")` for runtime data. This fork has its own identity. First startup copies the legacy check-in database only when the destination is absent and old check-in is disabled; preserve the original and a SQLite backup. Keep old check-in handlers disabled while friend-card is active.
- Never delete or rebuild a database on startup. Add a versioned migration and backup before changing the SQLite schema.
- `_conf_schema.json` is the configuration source of truth. Update `README.md` and `docs/project/configuration.md` with every configuration change.
- Import plugin logging with `from astrbot.api import logger`; do not add a Python logging fallback or swallow unexpected errors.
- Reuse installed dependencies. Keep `requirements.txt` limited to packages used by retained check-in features.

## Verification and documentation

- Read and follow `docs/dev/testing.md` for checks relevant to the changed behavior.
- Keep user commands, permissions, configuration, reward limits, card dimensions, and shop items in sync with the implementation.
- Do not claim a test, visual check, deployment, or migration succeeded unless it was actually performed.

- Image quota connects to `astrbot_plugin_image_generation` with per-sender quota support. Purchased daily entitlements and rice debit commit in one SQLite transaction. The reversible instance hook reuses the native quota check on a copied accounting view, preserving original usage, policies, and reservations. Keep the old configuration keys; never instantiate the Omnidraw bridge.
