# Mail

The **Mail** page sends and receives e-mail, delivers sign-in codes and mails access reports. Installing a mail server is optional: composing, codes and reports also work with any outside SMTP service entered under Settings > E-mail.

| | Linux (Postfix) | Windows (hMailServer) |
|---|---|---|
| Send, sign-in codes, alerts, reports | yes | yes |
| Domains, mailboxes, aliases, DKIM, inbox, queue | on the Mail page | hMailServer Administrator |

The examples use `example.com`. Replace it with a domain whose DNS you control. Everything below applies the same way on any Linux distribution, any provider (Oracle, AWS, Azure, GCP, a home server, a VPS) and any DNS host. The provider-specific notes call out where to look, not a fixed path, because every provider's console is laid out differently.

## Set up

1. **Mail > Overview**: press **Set up mail server** (or **Configure and start** when Postfix is already installed).
2. **Mail > Domains**: add the sending domains, for example `people.example.com` and `nr.example.com`, then turn on DKIM signing.
3. Open **DNS records** for each domain, create the MX, SPF, DKIM and DMARC records at your DNS host, create the A record for the mail server name, then press **Check now**.
4. **Mail > Settings**: set **Panel sends as** (for example `no-reply@nr.example.com`), the mail server name and the public IP address.
5. **Mail > Overview**: run the health checks, including the outgoing port 25 test.

If **Overview** still shows "Install a mail server" after installing Postfix yourself (outside the panel), restart the panel once. It detects an existing server on 127.0.0.1:25 at startup.

## Before you start: what to have ready

Gather these first; every provider calls them something slightly different, and having them in hand avoids most of the back-and-forth below.

- **A domain and its DNS control panel.** Any registrar works (Cloudflare, Spaceship, Namecheap, Route 53, your provider's own DNS). You need to add TXT, MX, A and sometimes CNAME records there.
- **The server's public IPv4 address**, from your provider's console, not from inside the VM (a VM often only sees a private address).
- **A hostname for the mail server itself**, such as `mail.example.com`, separate from the panel's own address. This is what the server introduces itself as (HELO/EHLO) and what the PTR record should resolve to.
- **A way to open a port in your provider's network layer**, in addition to the OS firewall. Cloud providers filter at both: a security group / security list / NSG at the provider, and `ufw`/`iptables`/`firewalld` on the VM. Both must allow the port, not just one.

## Outgoing port 25 is very often blocked

This is the single most common blocker, and it has nothing to do with the panel, Postfix, or your DNS records. Most consumer ISPs and most cloud providers block outbound TCP port 25 by default, to stop spam from compromised VMs. The symptom is always the same in **Mail > Queue and log**: the message is accepted and queued, then every delivery attempt ends in `Connection timed out` while Postfix tries to reach the recipient's mail server.

Check this directly before changing anything else:
```
nc -vz -w 5 gmail-smtp-in.l.google.com 25
```
A timeout confirms the block; `succeeded` means port 25 itself is open and the problem is elsewhere (DNS, firewall on the receiving side, etc).

There are two ways out, and you do not need both:

**A. Ask the provider to lift the block.** Most providers have a support request or self-service form for this (search the provider's name plus "unblock port 25" or "SMTP port 25"). It can take anywhere from minutes to a few days, and some providers only grant it on paid tiers or after the account has some history. If approved, nothing else about your setup changes: direct delivery works as configured.

**B. Use a smart host (an authenticated relay on port 587 or 465).** This works everywhere immediately and is the more reliable default. In **Mail > Settings > Smart host**, enter the relay's hostname, port, username and password. Any of these work: a transactional-email service (free tiers are common and change often, so check current terms before picking one), the cloud provider's own "email sending" service if it has one (these usually live under a name like "Email Delivery", "Simple Email Service" or "Communication Services" in the provider's console, separate from the VM/compute section), or even your own existing mailbox with an app password (quick to set up, but outgoing mail will show your own address unless the provider supports sending aliases).

Whichever relay you pick, you will be given an SPF `include:` value and sometimes a DKIM value. Add the SPF include into your single SPF TXT record (merge it in — a domain can only have one SPF record, so append `include:...` before the final `~all`, never add a second `v=spf1` record). If the relay issues its own DKIM, you can run it alongside the panel's own DKIM key; having two valid signatures is fine.

**If a relay login fails with "No worthy mechs found" or "no mechanism available":** Postfix is missing its SASL plain-text login plugin. This happens when Postfix was installed before a smart host was configured, or on a minimal/manually-installed image. Apply settings installs the missing package automatically on supported distributions; if it reports it can't, install it yourself (`libsasl2-modules` on Debian/Ubuntu, `cyrus-sasl-plain` on Fedora/RHEL/openSUSE, `cyrus-sasl` on Arch/Alpine) and restart Postfix.

## Open the right ports, in both places

A cloud VM typically has two firewalls stacked on top of each other: the provider's network-level filter (whatever it is called on your provider) and the OS-level firewall inside the VM (`ufw`, `firewalld`, or raw `iptables`). A port must be open in **both** for traffic to get through — opening only one is the most common reason "receiving still doesn't work" after DNS looks correct.

- **Port 25 inbound**, if you want to receive mail. Open it at the provider's network layer and inside the VM.
- **Port 587 outbound**, if you use a smart host. Most providers allow general outbound traffic by default; only check this if a connection to the relay itself times out (`nc -vz -w 5 <relay-host> 587`).
- Check the VM's own firewall state before guessing: `sudo iptables -L INPUT -n --line-numbers` (or `sudo ufw status numbered`, or `sudo firewall-cmd --list-all`, depending on what's installed). Some provider images ship with extra `iptables` rules alongside `ufw`, and the first matching rule wins regardless of what `ufw` separately reports, so check both.
- If you add a rule directly with `iptables`, make it survive a reboot (`sudo netfilter-persistent save` on Debian/Ubuntu, or the equivalent for your distribution), or it will silently disappear on the next restart.

## DNS records: general notes that save time

- At most registrars, a record's "Host" or "Name" field takes only the part before your domain (`mail`, not `mail.example.com`); the registrar appends the domain itself. A few want the full name, or `@` for the bare domain. If a record you just added shows as "Missing" on **Check now**, this is the first thing to check, alongside a copy-paste error in the value.
- DNS propagation is genuinely not instant. Expect minutes, occasionally longer. "Check now" queries public resolvers directly and can flip between Missing and Found for a short while after you add or edit a record as different resolvers catch up — this is normal and not a sign anything is broken, as long as it settles to Found within an hour or so.
- A PTR (reverse DNS) record almost never lives at your DNS host — it's set at whichever provider owns the IP address, usually under the instance's or the IP's own settings, not under "DNS". Not every provider exposes this to customers at all; if yours doesn't and you need it, a smart host sidesteps the requirement entirely, since the relay's own IP already has a PTR record.
- The MX record's target must be an A-record hostname (`mail.example.com`), never a bare IP and never a CNAME.
- If your mail server's HELO/EHLO name resolves to the provider's generic internal hostname (health checks flag this) instead of the name you intended, set it explicitly under **Mail > Settings > Server name** rather than relying on whatever the OS reports.

## Send and receive

- **Compose** sends as the panel address, a mailbox, an alias, or any name at an added domain. Check the recipient's Spam folder on the first message.
- To receive, open inbound port 25 in the provider's firewall and on the server, then add a mailbox or an alias that forwards to your own inbox.
- The command line sends too: `whasp mail send you@example.net --from hr@people.example.com --subject Hello --body "First message"`.
- A message stuck in the queue after you fix the underlying problem does not wait for its next scheduled retry: flush it with `sudo postqueue -f`, and inspect what's queued with `sudo postqueue -p`.

## Sign-in codes

Under **Settings > Security**, turn on **E-mail code** and confirm the address that should receive codes. Keep the authenticator app enabled as well, so either one can be used and a mail outage does not lock you out. `whasp mfa reset` on the server clears both. The address sending the code must be one of your added domains, or the panel's own address — it is rejected otherwise with "you can send as the panel's address or as an address at a domain added on the Mail page".

## Alerts and reports

**Mail > Security reports**:

- **Sign-in alerts**: every sign-in, or only from a new address or device.
- **Access report**: weekly (every 7 days) or monthly (every 30 days), with an optional PDF.
- **SSH and Remote Desktop sign-ins**: read from the system journal or Windows event log. The panel needs permission to read them (root or Administrator).

Scheduled reports and SSH alerts run while the web panel is running. `whasp mail report` sends one immediately and `whasp mail report --pdf access.pdf` saves it to a file.

Sign-in history is kept in `logs/logins.jsonl` under the config folder, follows `audit_retention_days`, and is included in privacy export and delete.

## Fastest path, end to end

Once you know your provider blocks port 25 (most do), this order avoids nearly all of the back-and-forth above:

1. Pick a smart host before touching DNS. Decide this first; it changes which SPF record you publish, so publishing it twice is wasted time.
2. Add the domain in **Mail > Domains**, turn on DKIM, and publish all of its DNS records — MX, SPF (with the relay's `include:` already merged in), the panel's DKIM TXT, DMARC, and the mail server's A record — in one pass.
3. Set the mail server name explicitly under **Mail > Settings**, rather than trusting auto-detection.
4. Enter the smart host under **Mail > Settings > Smart host** and apply. If it fails with a SASL/mechanism error, install the SASL plugin for your distribution and retry.
5. Only then run the health checks and send a test message. Checking before steps 2 to 4 are done just reproduces the same two or three errors this guide already covers.
6. If you also want to receive mail, open port 25 inbound at both firewall layers and confirm with a connection test from outside the server before relying on it.
