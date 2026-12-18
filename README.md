# ParkShare

Responsive peer-to-peer neighborhood parking web application built with vanilla HTML/CSS/JS, Python 3 (`server.py`), and a local SQLite database (`parkshare.db`). Uses Indian Rupees (`₹`) and **simulated payments only**.

## Run Locally

```sh
python3 server.py
```

Then open `http://127.0.0.1:4173/` in your browser.

### Demo Accounts & Password Behavior
- When `PARKSHARE_ENABLE_DEMO_SEED` is enabled (default in local development), the server seeds sample owners and drivers on first run if `profiles` is empty.
- Demo accounts are assigned the password from `PARKSHARE_DEMO_PASSWORD` if set, or a randomly generated strong password printed to the server console (`stderr`) at seed time.
- To set or reset a password for any existing account from the command line:
  ```sh
  python3 server.py --set-password user@example.com
  ```

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full API table, security rules, and deployment limits.
