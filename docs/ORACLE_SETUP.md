# Run it 24/7 on a free Oracle Cloud server

Your computer only trades while it's awake. A free Oracle Cloud server runs the kit around the clock. This takes about 20 minutes the first time.

## 1. Create the Oracle Cloud account

1. Go to https://www.oracle.com/cloud/free/ and sign up for the **Free Tier**.
2. Oracle asks for an email, a phone number and a credit card. The card is for identity checks; **Always Free** resources aren't charged.
3. Pick a **home region** close to you. You can't change it later.

## 2. Create the server

1. In the Oracle console: **Compute → Instances → Create instance**.
2. **Image:** Canonical Ubuntu **24.04**.
3. **Shape:** Ampere **VM.Standard.A1.Flex** with 1 OCPU and 6 GB memory (marked "Always Free eligible").
   If Oracle says it's out of capacity, try another availability domain, or pick **VM.Standard.E2.1.Micro** (also free, slower).
4. **Networking:** let it create a new virtual cloud network with a **public subnet**, and keep **Assign a public IPv4 address** on.
5. **SSH keys:** choose **Generate a key pair for me** and **download the private key**. Keep that file safe; it's how you log in.
6. Click **Create**. When it's running, copy its **Public IP address**.

## 3. Open the web ports

The dashboard is served over HTTPS, so ports 80 and 443 have to be open.

1. On the instance page, click the **subnet** link, then its **Security List**.
2. **Add Ingress Rules**:
   - Source CIDR `0.0.0.0/0`, IP protocol **TCP**, destination port range `80,443`.
3. Save. (The install script opens the same ports in the server's own firewall.)

## 4. Log in to the server

On a Mac (Terminal) or Windows (PowerShell):

```sh
chmod 600 ~/Downloads/ssh-key-*.key        # Mac/Linux only
ssh -i ~/Downloads/ssh-key-*.key ubuntu@YOUR_PUBLIC_IP
```

Type `yes` the first time it asks about the fingerprint.

## 5. Install the kit

```sh
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/aabrole/agentic-trading-kit.git
cd agentic-trading-kit
bash deploy/install.sh
```

At the end it prints:

```
Dashboard:  https://YOUR-IP-WITH-DASHES.sslip.io
Login:      me
Password:   ...   (shown once; save it in your password manager)
```

Open that address. (If the page doesn't load yet, wait a minute for the HTTPS certificate, and double-check step 3.)

## 6. Connect Robinhood and test

1. On the dashboard: **Connect Robinhood**, finish Robinhood's agent account setup and verification, tap **Allow**.
2. You land on a page that won't load, starting with `http://localhost`. Copy the whole address, paste it on the dashboard, tap **Finish connecting**.
3. Tap **Refresh scan** and read "Next session plan".
4. Test the full trading path without placing orders:

```sh
~/agent-kit/.venv/bin/python ~/agent-kit/app/run.py --dry-run
```

## 7. Turn trading on

```sh
sudo systemctl enable --now agent-trade.timer
```

From now on, orders go out at 9:40 AM ET on trading days and wait for your approval in the Robinhood app. Pause anytime with **Pause agent** on the dashboard, or turn the schedule off:

```sh
sudo systemctl disable --now agent-trade.timer
```

## Updating, or switching strategies

```sh
cd ~/agentic-trading-kit && git pull && bash deploy/install.sh
nano ~/agent-kit/config.json        # "strategy": "your_folder_name"
```

Your login, history and settings live in `~/agent-kit/state/` and survive updates.

## Good to know

- Oracle can reclaim Always Free servers that sit almost completely idle for a week. The kit's 5-minute pulse keeps it lightly busy, but check your Oracle email for warnings.
- Useful commands: `systemctl list-timers 'agent-*'` (schedule), `journalctl -u agent-trade -n 50` (last trading run's log).


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
