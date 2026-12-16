# Mail

The **Mail** page sends and receives e-mail, delivers sign-in codes and mails access reports. Installing a mail server is optional: composing, codes and reports also work with any outside SMTP service entered under Settings > E-mail.

| | Linux (Postfix) | Windows (hMailServer) |
|---|---|---|
| Send, sign-in codes, alerts, reports | yes | yes |
| Domains, mailboxes, aliases, DKIM, inbox, queue | on the Mail page | hMailServer Administrator |

The examples use `example.com`. Replace it with a domain whose DNS you control.

## Set up

1. **Mail > Overview**: press **Set up mail server** (or **Configure and start** when Postfix is already installed).
2. **Mail > Domains**: add the sending domains, for example `people.example.com` and `nr.example.com`, then turn on DKIM signing.
3. Open **DNS records** for each domain, create the MX, SPF, DKIM and DMARC records at your DNS host, create the A record for the mail server name, then press **Check now**.
4. **Mail > Settings**: set **Panel sends as** (for example `no-reply@nr.example.com`), the mail server name and the public IP address.
5. **Mail > Overview**: run the health checks, including the outgoing port 25 test.

## Outgoing port 25

Many cloud providers block it. In **Mail > Settings > Smart host**, enter an SMTP service that accepts port 587, with its user name and password. Verify your domains with that service and publish the SPF and DKIM records it gives you.

Direct delivery also needs a reverse DNS (PTR) record for the public address, set at the hosting provider. Without it large providers reject or spam-folder the mail.

## Send and receive

- **Compose** sends as the panel address, a mailbox, an alias, or any name at an added domain. Check the recipient's Spam folder on the first message.
- To receive, open inbound port 25 in the provider's firewall and on the server, then add a mailbox or an alias that forwards to your own inbox.
- The command line sends too: `whasp mail send you@example.net --from hr@people.example.com --subject Hello --body "First message"`.

## Sign-in codes

Under **Settings > Security**, turn on **E-mail code** and confirm the address that should receive codes. Keep the authenticator app enabled as well, so either one can be used and a mail outage does not lock you out. `whasp mfa reset` on the server clears both.

## Alerts and reports

**Mail > Security reports**:

- **Sign-in alerts**: every sign-in, or only from a new address or device.
- **Access report**: weekly (every 7 days) or monthly (every 30 days), with an optional PDF.
- **SSH and Remote Desktop sign-ins**: read from the system journal or Windows event log. The panel needs permission to read them (root or Administrator).

Scheduled reports and SSH alerts run while the web panel is running. `whasp mail report` sends one immediately and `whasp mail report --pdf access.pdf` saves it to a file.

Sign-in history is kept in `logs/logins.jsonl` under the config folder, follows `audit_retention_days`, and is included in privacy export and delete.
