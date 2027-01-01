# Security

## How Desk Dock protects you

- **Encrypted link:** the phone talks to the laptop over https. On first start, each laptop makes its own small
  certificate authority (`tls/ca.key` never leaves that laptop). It is limited to home-network addresses, so it
  can't be used to impersonate real websites.
- **Key:** every request needs the laptop's key. Eight different wrong keys block that device for 5 minutes.
- **Only your network:** the station ignores devices outside home-network address ranges (or everything except the
  laptop's hotspot, with `"only_hotspot": true`). It never falls back to unencrypted http for the phone.
- **The phone can't run new commands:** buttons that run programs are defined only in `config.json` on the laptop.
  From the phone you can only add `http(s)` website links.
- **Other websites can't use it:** requests from other sites' pages, foreign host names (DNS rebinding) and
  non-JSON actions are refused, and responses carry a strict Content-Security-Policy.
- **Signed updates:** updates come only from this repository's GitHub Releases. The checksum list must be signed
  with the author's release key (its public half is in `updater.py`), the download must match it, and the zip may
  only contain files inside one `Desk Dock/` folder. Your settings, data, key and certificate are never touched,
  and the old version is restored if the new one doesn't start.

Outside services the laptop contacts: Open-Meteo (weather), LRCLIB (lyrics), Google's favicon service (website
icons), and GitHub (update check, once a day; turn off with `"update_check": false`).

## Reporting a problem

Please don't open a public issue for security problems. Use GitHub's **Report a vulnerability** button
(Security tab of this repository) to report it privately. Include what you found and how to reproduce it.
