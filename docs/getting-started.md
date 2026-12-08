# Getting started

This page takes you from an empty Linux machine to a working portal. Plan for about an hour on a PC, and up to
an hour of mostly waiting on a Raspberry Pi (image downloads and first starts take longer there).

## 1. Prepare the machine

1. **Pick the hardware.** Any 64-bit x86_64 PC, mini PC or server, or a Raspberry Pi 4/5 with a 64-bit OS. As a guide:

   | RAM | What fits |
   |---|---|
   | 4 GB | the portal, plus a few light apps (Vaultwarden, Mealie, Uptime Kuma, IT-Tools ...) |
   | 8 GB | add Immich, Paperless-ngx, Nextcloud |
   | 16 GB or more | everything, including the media apps |

   The wizard shows a RAM estimate next to every app and adds it up against your machine.

2. **Install the operating system:** Debian 12 or 13, Ubuntu 24.04 LTS, or Raspberry Pi OS (64-bit). A plain server installation is enough.
3. **Give the server a fixed LAN IP.** Reserve an address for it in your router. The kit binds Caddy to this address; if the address changes later, the portal stops answering.
4. **Check the disk space.** The wizard checks it for you, but plan for room for your own files: photos, documents and media are the big users.
5. **On a Raspberry Pi:** add `cgroup_enable=memory cgroup_memory=1` to `/boot/firmware/cmdline.txt` (one line, separated by spaces) and reboot.
   Without it the kernel cannot enforce container memory limits, and the kit warns that the limits of the large apps do not apply.
6. **Decide how you want to reach it** (see [Options explained, section 3](OPTIONS.md#3-access-from-outside)). The safest and simplest is **home network only**,
   with the WireGuard VPN for use away from home. You don't need a domain for that.

## 2. Get the kit

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/BouncingToad/PortalMultiKit.git
cd PortalMultiKit
```

No git? Download the repository as a ZIP from GitHub's **Code** button and unpack it.

## 3. Check the required programs

```bash
sudo ./portal-setup --check
```

This changes nothing. It lists each required program as `ok` or `MISSING`. Exit code 0 means everything is there.
If something is missing, the wizard offers to install it later, after you say yes; you can also install it yourself first.

## 4. Run the wizard

```bash
sudo ./portal-setup
```

The wizard is a menu-driven terminal program. Use the arrow keys, Tab and Enter. It asks, in this order:

| Step | What you decide |
|---|---|
| Language | German or English for the installer |
| System check | the wizard reads architecture, RAM, disk space and free ports; nothing to answer |
| Use cases | what you want to do (photos, files, passwords, documents, media, network ...); this pre-selects apps |
| Apps | the final app list, filtered for your CPU, with a RAM estimate |
| Access | home network only, Cloudflare Tunnel, or your own reverse proxy, and which apps may be reachable from the internet |
| Domain and names | the domain (`home.local` is suggested for home-network mode) and the sub-names of the apps |
| Security | second factor required or optional |
| Network | the server's LAN IP, the DNS service (Pi-hole or Technitium), WireGuard, where data is stored |
| Groups | who sees which app (suggestions: "Family" and "Media") |
| People | name, e-mail, admin yes/no and groups for each person |
| App settings | for example Immich recognition, Nextcloud upload size, the VPN provider for downloads |
| **Summary** | every section can be changed here; only **Install** starts the work |

**Nothing is changed on your system before you choose Install.** You can quit at any time. Your answers are saved
in `/opt/portal/answers.json` and can be reopened with `sudo ./portal-setup --edit`.

## 5. Wait for the installation

The installer pulls the container images, starts Authentik first, wires each app to the portal login, creates the people you entered,
and finishes with the self-test. On a PC this takes around 20 minutes; on a Raspberry Pi 4 about 40. During the image download it prints a progress line
about once a minute.

When it finishes, read `/opt/portal/REPORT.txt`. It contains:

- the addresses of the portal and each app,
- a **one-time setup link for each admin** (valid 24 hours),
- the list of steps still left to you, for example router settings and installing the root certificate.

The installer also offers to save an **encrypted emergency sheet** with every generated password. Do it, and keep the sheet
away from the server (a password manager, or a printout in a safe).

## 6. Finish the setup on your side

Depending on your choices, these steps come from the report:

- **DNS:** make the names resolve to the server. In home-network mode, enter the server's address as the DNS server in your router (or in the devices), or add the names to the router.
  Pi-hole or Technitium on the server answers them.
- **Root certificate:** in home-network mode, install `/opt/portal/ca/root.crt` on each device ([how-to](OPTIONS.md#8-installing-the-root-certificate-home-network-mode-only)).
- **Router:** with your own reverse proxy, forward TCP 80 and 443 to the server; for WireGuard, forward UDP 51820.
- **Cloudflare Tunnel:** run `sudo ./portal-ctl tunnel` and enter the tunnel token.
- **VPN for downloads:** run `sudo ./portal-ctl vpn` and enter your provider's details. Until then, gluetun and qBittorrent stay off.
- **Indexers, Jellyfin's first-run wizard, a Kuma notification channel:** the self-test lists these as `INFO` (manual steps).

## 7. First login

1. Open the admin's **setup link** from the report. Choose a password and set up a second factor (if it is required).
2. Sign in at `https://portal.<your-domain>`. You see a tile for each app you may use.
3. Send each other person their own link: `sudo ./portal-ctl link <username>`. Share it through a private channel, not by group chat.
4. Run the self-test any time: `sudo ./portal-ctl test`.

## What next?

- Day-to-day operation, updates and backups: [User manual](manual.md).
- Why things are built the way they are: [How it works](how-it-works.md).
- Something locked? [Recovery](RECOVERY.md).
