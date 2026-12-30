# Headless machine onboarding: `fleet onboard`

Status: in progress. `fleet onboard` is built with tests: enrollment, dotfiles, agent, short SSH name (commit and push), and the bb machine. `--account`, `--bb-door`, and `fleet bootstrap` (dotfiles and tools only, for a machine outside the fleet) are built with tests, and the Fleet app runs them. Not built: the broker deploy, and the `brev-up` change.
Updated: 2026-12-29

## Goal

One command on the admin laptop takes a machine that only has SSH and puts it in the fleet, with the dotfiles installed. Today it takes several commands, and some steps are not written down. The optional last phase also adds the machine to bb as an execution machine, over the fleet door.

```
fleet onboard [USER@]HOST NAME [--jump ALIAS] [--fleet-config PATH] [--no-alias] [--no-bb] [--host-key SHA256:FINGERPRINT]
              [--account USER [--sudo]] [--bb-door HOST:PORT --bb-peer NAME]
```

## What exists now

| Step | Tool today | Gap |
|---|---|---|
| Install fleet and dotfiles, enroll, renew timer | `fleet invite NAME --dotfiles`, piped to `ssh HOST bash -s` | Works, but has no entry point except `brev-up` |
| Enroll over SSH | `fleet enroll-remote HOST NAME` | Needs `~/.local/bin/fleet` on the machine already. Does not install the timer |
| Agent and pylon | `fleet agent install`, `fleet install-pylon` | Separate commands |
| Short SSH name for other machines | `broker/ssh-hosts.json` in fleet-config | Edited by hand, then deployed to the broker host |
| Create the instance, join, start a bb server | fleet-config `provision/brev-up` | Brev only. Installs a bb server, which an execution machine does not need |

`brev-up` already does most of the work after SSH answers. The plan is to move those steps into `fleet onboard` and make `brev-up` call it, so there is one implementation.

## Steps of `fleet onboard`

Each step converges, so a failed run is repaired by running the same command again. This is the rule `fleet worker enroll` already follows.

1. Check the host key, then that `ssh HOST true` works. `--jump` adds a `ProxyJump`.
   With `--account`, create that Linux account through the admin login first. It gets the fleet CA line in `authorized_keys`, so the laptop logs in to it with its fleet SSH certificate. The later steps use that account.
2. Send `fleet invite NAME --dotfiles` to the machine on stdin, as `brev-up` does. This installs the dotfiles, installs `fleet`, enrolls, and runs `fleet timer install`.
3. Run `fleet agent install` on the machine. `fleet install-pylon` is not part of it, as in `brev-up`.
4. Add the machine to `broker/ssh-hosts.json` in a fleet-config checkout (`--fleet-config`, default `~/repos/fleet-config`, cloned from the dotfiles' GitHub account when missing), then commit and push that file. A jump host must name an alias that the file lists earlier, or the broker does not start. Print the deploy step.
5. The bb machine (see below), unless `--no-bb`.
6. Check: `fleet status` on the machine shows the name.

Tailscale is not part of `fleet onboard`. The owner ruled on 2026-10-30 that joining the tailnet is a manual step and not needed by default. The fleet door and a fleet tunnel give a machine a path to the server without it. `brev-up` keeps its own optional join until it calls `fleet onboard`.

## Dotfiles on the machine

`fleet invite --dotfiles` runs `bootstrap.sh` first. Without a terminal, `bootstrap.sh` stops unless `DOTFILES_NAME` and `DOTFILES_EMAIL` are set. It then uses the prompt defaults, which means class `sudo` or `nosudo` is detected, and the 1Password question is answered no. Under `ssh bash -s` there is no terminal, so `fleet onboard` must send both variables ahead of the script. It reads them from the laptop's chezmoi data. `join.sh` passes its commit to `bootstrap.sh` as `DOTFILES_REF`, so the machine gets the dotfiles of the commit that the laptop approved, not the newest ones.

## Short SSH name

The short names come from the broker (`GET /v1/ssh-hosts`). Every machine writes them into `~/.ssh/fleet/config` on each `fleet renew`. The broker reads `ssh-hosts.json` from `/etc/fleet-broker/`, and `broker/install.sh` copies it there and restarts the service. A new entry needs a commit and that deploy. Whether the broker also reloads the file without a restart has not been checked.

An entry has an alias, a hostname, a user, an optional jump host, and a host key alias. A machine that is not on the tailnet has its public address or DNS name as the hostname and its own name as the host key alias.

## Hazards

- **First contact.** The fleet SSH settings trust new hosts on first use only inside the tailnet, where WireGuard authenticates the peer. A raw public address has no such protection. `fleet onboard` shows the fingerprint of an unknown key and sends nothing before a yes at the terminal or a matching `--host-key`.
- **Token exposure.** The fleet enrollment token and the bb enrollment command travel on SSH standard input only. The bb command stays in a scratch folder on the laptop that is removed on exit.
- **No sudo.** The no-sudo class installs into `$HOME`, and `fleet door` needs sudo. A machine that is only a door client needs no sudo, because `fleet tunnel` runs as a user service.
- **Revocation.** `fleet kill NAME` revokes all certificates of a machine and removes it from bb. Its SSH certificates end within 24 hours.

## bb phase

Built. bb chooses the address in the enrollment command from its server routes. `fleet onboard` reads the address from that command and proves that the machine reaches it. When it is `http://127.0.0.1:38900`, the local end of the fleet `bb` tunnel, `fleet onboard` first copies the laptop's own tunnel to the machine.

`--bb-door` is for a machine that is not in the tailnet, when bb gives out its tailnet address. bb has one address for all machines, so `fleet onboard` changes it in two places: in the printed command, and in the first line of the install script, from which bb's installer takes the address that it keeps. The machine learns bb's other addresses later, but uses one only when it answers. bb's own **Local network** route was rejected: it is plain HTTP, and the machine keys would cross the network unencrypted.

Checked on 2026-12-28 with a separate bb 0.52.0 server in a container, with **Require sign-in** on and an address that did not resolve: the machine enrolled and connected, and another user of the machine got 401 from bb through the tunnel port.

It runs `bb machine create --provider manual`, checks the address, sends the printed command to the machine on standard input, and renames the host to NAME. A failure after the host exists removes the pending host. The step does nothing when a bb machine with that name exists.

`bb-server-service install` from `brev-up` is not part of this. That installs a server.

## Broker deploy (not built)

The broker reads `ssh-hosts.json` once, at start, so a new alias works for other machines only after `broker/install.sh` runs on the CA host. `fleet onboard` commits and pushes the file and prints the deploy step. Running the deploy from `fleet onboard` restarts the shared broker, so it needs the owner's ruling first.

## Open questions

- Which machine runs the fleet door, and where it forwards. Read `/etc/fleet-door/nginx.conf` on the door machine. The alias `bb` in `ssh-hosts.json` and the tunnel peer on the laptop name different machines, so do not assume they are the same.
- Whether `brev-up` sets `DOTFILES_NAME` and `DOTFILES_EMAIL`, or the invite command carries them.
- The host key decision above.

## Tests

Tests land with the code, written first, in `test/test-fleet.py` with a fake `ssh` on `PATH`:

- `onboard` sends the token on stdin and never in an argument.
- A second run after a failure in step 3 does not repeat step 2 and exits 0.
- The `ssh-hosts.json` change is added once and is not added twice.
- A host name with `user@` and with `--jump` passes validation. A name with a space or a leading dash is refused.
- `DOTFILES_NAME` and `DOTFILES_EMAIL` are in the script that the machine receives.
- No Tailscale command is sent.
- The token's key file on the laptop is removed (a first version leaked it, because `$(...)` loses the cleanup entry).

## Order of work

1. Done: `fleet onboard` with tests, the README section, and the bb step.
2. `brev-up` changed to call `fleet onboard`, and its moved steps removed.
3. The broker deploy, after the owner's ruling.

## Review

A cross-family design review, up to two rounds, before any code.
