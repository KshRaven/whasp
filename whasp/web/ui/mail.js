'use strict';
/* Mail tab: server status and setup, inbox, compose, domains and mailboxes with DNS help, settings, queue and log. */
(() => {
  window.WHASP_UI = window.WHASP_UI || {};
  window.WHASP_UI.mail = (view, ext, A) => {
    const { h, I, call, post, toast, card, badge, kv, emptyState, skeleton, when, modal } = A;
    const S = A.state;
    const TABS = [['overview', 'Overview', 'server'], ['inbox', 'Inbox', 'mail'], ['compose', 'Compose', 'edit'], ['domains', 'Domains', 'globe'],
      ['settings', 'Settings', 'settings'], ['reports', 'Security reports', 'shield-check'], ['logs', 'Queue and log', 'file-text']];
    let draft = null, cur = (TABS.find(t => t[0] === S.sub) || TABS[0])[0], status = null;
    const bar = h('div', { class: 'tabs', role: 'tablist' }), pane = h('div', { class: 'col', role: 'tabpanel' });
    const guard = f => async (...a) => { try { return await f(...a); } catch (e) { toast(e.message, true); } };
    const copy = async t => { try { await navigator.clipboard.writeText(t); toast('Copied'); } catch { toast('Copy is not allowed in this browser', 'warn'); } };
    const btn = (label, icon, fn, cls = '') => h('button', { type: 'button', class: cls, onclick: guard(fn) }, icon ? I(icon) : null, label);
    const note = (kind, title, text, ...actions) => h('div', { class: 'notice ' + kind }, I(kind === 'bad' ? 'alert-circle' : 'alert'), h('div', {}, h('h3', {}, title), h('p', {}, text), actions.length ? h('div', { class: 'row' }, actions) : null));
    const table = (cols, rows, empty) => rows.length ? h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl' }, h('thead', {}, h('tr', {}, cols.map(c => h('th', {}, c)))), h('tbody', {}, rows))) : h('p', { class: 'muted' }, empty);
    const lvl = l => badge('', l, l === 'ok' ? 'OK' : l === 'warn' ? 'Check' : 'Problem');

    function paintTabs() {
      bar.replaceChildren(...TABS.map(([id, title, icon]) => h('button', { type: 'button', class: 'tab', role: 'tab', 'aria-selected': id === cur, onclick: () => show(id) }, I(icon), title)));
    }
    async function show(id) {
      cur = id; S.sub = id; history.replaceState(null, '', '#mail/' + id); paintTabs();
      pane.replaceChildren(skeleton(4));
      try { status = await call('mail', 'status'); const el = h('div', { class: 'col' }); await TAB[id](el); pane.replaceChildren(el); }
      catch (e) { pane.replaceChildren(note('bad', 'This page failed to load', e.message)); }
    }

    /* ---------- overview ---------- */
    const setup = async () => {
      const ok = await A.confirm({ title: status.local_installed ? 'Configure the mail server?' : 'Set up a mail server?', icon: 'mail', ok: status.local_installed ? 'Configure' : 'Install',
        text: status.platform === 'windows' ? 'Installs hMailServer through Chocolatey (install Chocolatey first). Set its administrator password in the hMailServer Administrator tool afterwards.'
          : 'Installs Postfix if it is missing, then configures it for hosted domains and mailboxes. Existing Postfix settings are kept. Runs in the background; follow it in the console.' });
      if (ok) A.handle(await post('mail', 'setup', {}), 'Set up mail server');
    };
    const runChecks = async (box, net) => {
      box.replaceChildren(skeleton(3));
      const rows = await call('mail', 'checks', { net: net ? '1' : '' });
      box.replaceChildren(table(['', 'Check', 'Result'], rows.map(r => h('tr', {}, h('td', {}, lvl(r.level)), h('td', { class: 'cell-main' }, r.title), h('td', {}, r.detail))), 'No checks.'));
    };
    const TAB = {
      async overview(el) {
        const s = status, src = { local: 'the mail server on this machine (127.0.0.1:25)', custom: 'the SMTP server from Settings > E-mail', none: 'nothing yet' }[s.source];
        if (s.source === 'none') el.append(note('warn', s.local_installed ? 'The mail server is installed but not answering on port 25' : 'No mail server yet',
          s.local_installed ? 'Start it from Services, or press Configure to let the panel enable and start it.' : 'Install one here, or enter an outside SMTP service under Settings > E-mail. Sign-in codes and reports need one of them.',
          s.manageable || s.platform === 'windows' ? btn(s.local_installed ? 'Configure and start' : 'Set up mail server', 'download', setup, 'primary sm') : null));
        el.append(card('Status', kv([['Panel mail goes out through', src], ['Panel sends as', s.from], ['Server name', s.hostname], ['Public address', s.public_ip || 'not set (Settings)'],
          ['Domains / mailboxes / aliases', s.manageable ? `${s.domains} / ${s.mailboxes} / ${s.aliases}` : 'managed outside the panel on this system'], ['Smart host', s.relay ? 'in use' : 'none (direct delivery)']]),
          s.source !== 'none' && s.manageable ? h('div', { class: 'form-foot' }, btn('Apply settings again', 'refresh', async () => { A.handle(await post('mail', 'apply', {}), 'Mail server'); })) : null));
        const out = h('div'), box = card('Health checks', h('p', { class: 'card-d' }, 'Port 25 outgoing is blocked on many cloud providers. The second button tests it.'), out,
          h('div', { class: 'form-foot' }, btn('Run checks', 'check-circle', () => runChecks(out, false), 'primary'), btn('Include outgoing port 25 test', 'zap', () => runChecks(out, true))));
        el.append(box);
        el.append(card('Getting started', h('ol', { class: 'muted', style: { margin: 0, paddingLeft: '1.2rem', display: 'flex', flexDirection: 'column', gap: '.35rem' } },
          [['Domains: add the domain you send from, for example ', 'hr.example.com'], ['Publish the DNS records shown there at your DNS host (MX, SPF, DKIM, DMARC).', ''], ['Create a mailbox or an alias that forwards to your own inbox.', ''],
            ['Compose a first message to your Gmail address and check the Spam folder.', ''], ['Settings: choose the address for sign-in codes and reports, for example no-reply@nr.example.com.', '']].map(([a, b]) => h('li', {}, a, b ? h('code', {}, b) : null)))));
        runChecks(out, false).catch(() => {});
      },

      /* ---------- inbox ---------- */
      async inbox(el) {
        const folders = await call('mail', 'folders');
        if (!folders.length) return el.append(emptyState('mail', 'No mailboxes yet', 'Add a domain and a mailbox on the Domains tab.'));
        let box = S.mailBox && folders.some(f => f.box === S.mailBox) ? S.mailBox : folders[0].box, offset = 0, q = '';
        const sel = h('select', { 'aria-label': 'Mailbox', onchange: e => { box = S.mailBox = e.target.value; offset = 0; load(); } },
          folders.map(f => h('option', { value: f.box, selected: f.box === box }, f.label + (f.unread ? ` (${f.unread} new)` : ''))));
        const find = h('input', { type: 'search', placeholder: 'Search sender or subject…', 'aria-label': 'Search', onchange: e => { q = e.target.value; offset = 0; load(); } });
        const list = h('div'), info = h('span', { class: 'muted small' });
        const prev = btn('Newer', 'chevron-left', async () => { offset = Math.max(0, offset - 50); await load(); }, 'sm'), next = btn('Older', 'chevron-right', async () => { offset += 50; await load(); }, 'sm');
        async function load() {
          list.replaceChildren(skeleton(4));
          const r = await call('mail', 'messages', { box, offset, limit: 50, q });
          info.textContent = r.total ? `${offset + 1}-${Math.min(offset + 50, r.total)} of ${r.total}` : '';
          prev.disabled = offset === 0; next.disabled = offset + 50 >= r.total;
          list.replaceChildren(table(['From', 'Subject', 'Date'], r.items.map(m => h('tr', { style: { cursor: 'pointer', fontWeight: m.seen ? '' : '700' }, tabindex: 0, onclick: () => openMsg(box, m, load), onkeydown: e => { if (e.key === 'Enter') openMsg(box, m, load); } },
            h('td', {}, box === 'sent' ? m.to : m.from), h('td', {}, m.subject), h('td', { class: 'nowrap' }, when(m.date)))), q ? 'No message matches.' : 'This mailbox is empty.'));
        }
        el.append(card('Messages', h('div', { class: 'row' }, sel, h('div', { class: 'find grow' }, I('search'), find), btn('Refresh', 'refresh', load, 'sm')), list, h('div', { class: 'form-foot' }, prev, next, info)));
        await load();
      },

      /* ---------- compose ---------- */
      async compose(el) {
        const sd = await call('mail', 'senders'), d = draft || {}; draft = null;
        const list = h('datalist', { id: 'mail-from' }, [sd.system, ...sd.known].map(a => h('option', { value: a })));
        const mk = (label, attrs, tag = 'input') => { const i = h(tag, { 'aria-label': label, ...attrs }); return [h('div', { class: 'field wide' }, h('label', {}, label, i)), i]; };
        const [fF, from] = mk('From', { value: d.from || sd.system, list: 'mail-from' }), [fT, to] = mk('To', { value: d.to || '', placeholder: 'you@gmail.com, another@example.com' }),
          [fC, cc] = mk('Cc', { value: d.cc || '' }), [fS, subj] = mk('Subject', { value: d.subject || '' }), [fB, body] = mk('Message', { rows: 12, spellcheck: 'true' }, 'textarea');
        body.value = d.body || '';
        el.append(card('New message', h('p', { class: 'card-d' }, 'Send as the panel address, a mailbox, an alias, or any name at a domain you added. A copy is kept under Sent from the panel.'), list, h('div', { class: 'form-grid' }, fF, fT, fC, fS, fB),
          h('div', { class: 'form-foot' }, btn('Send', 'mail', async () => {
            if (!to.value.trim()) return toast('Add a recipient', true);
            A.handle(await post('mail', 'send', { from: from.value, to: to.value, cc: cc.value, subject: subj.value, body: body.value }), 'Send');
            subj.value = body.value = '';
          }, 'primary'))));
      },

      /* ---------- domains ---------- */
      async domains(el) {
        const d = await call('mail', 'domains');
        if (!d.supported) return el.append(note('warn', 'Managed outside the panel', 'Domains and mailboxes need Postfix on Linux. On Windows use the hMailServer Administrator tool. Composing, sending and reports on this page work with any SMTP server.'));
        if (!status.local_installed) el.append(note('warn', 'Postfix is not installed', 'Set it up from the Overview tab first.', btn('Open overview', 'server', () => show('overview'), 'sm')));
        const refresh = () => show('domains');
        const act = (fn, msg) => async () => { const r = await fn(); A.handle(r, msg); await refresh(); };
        const dom = A.fields.grid([{ name: 'domain', label: 'Domain', placeholder: 'people.example.com', required: true, help: 'A domain or subdomain you control. You add its DNS records afterwards.' },
          { name: 'receive', label: 'Receive mail for this domain', type: 'checkbox', value: true, help: 'Turn off for send-only domains.' }]);
        el.append(card('Domains', table(['Domain', 'Mail server', 'DKIM', 'Mailboxes', ''], d.domains.map(x => h('tr', {}, h('td', { class: 'cell-main' }, x.domain), h('td', {}, x.host), h('td', {}, badge('', x.dkim ? 'ok' : 'warn', x.dkim ? 'Signing' : 'Off')), h('td', {}, x.receive ? x.mailboxes : 'send only'),
          h('td', { class: 'act' }, h('div', { class: 'row' }, btn('DNS records', 'globe', () => dnsDialog(x.domain), 'sm'), btn('Remove', 'trash', async () => {
            if (await A.confirm({ title: 'Remove ' + x.domain + '?', text: 'Its mailboxes and aliases are removed from the server. Stored mail stays on disk.', ok: 'Remove', danger: true })) await act(() => post('mail', 'domain_remove', { domain: x.domain }), 'Remove domain')();
          }, 'sm danger'))))), 'No domains yet.'),
          dom.el, h('div', { class: 'form-foot' }, btn('Add domain', 'plus', act(() => post('mail', 'domain_add', dom.values()), 'Add domain'), 'primary'),
            !status.dkim_installed ? btn('Turn on DKIM signing', 'key', async () => A.handle(await post('mail', 'dkim_setup', {}), 'DKIM signing')) : null)));
        const mb = A.fields.grid([{ name: 'address', label: 'New mailbox', placeholder: 'hr@people.example.com', required: true }]);
        el.append(card('Mailboxes', table(['Address', ''], d.mailboxes.map(a => h('tr', {}, h('td', { class: 'cell-main' }, a), h('td', { class: 'act' }, btn('Remove', 'trash', async () => {
          const purge = await A.confirm({ title: 'Remove ' + a + '?', text: 'Press Remove and delete mail to erase its stored messages too, or Cancel to keep everything.', ok: 'Remove and delete mail', danger: true });
          if (purge) await act(() => post('mail', 'mailbox_remove', { address: a, purge: true }), 'Remove mailbox')();
        }, 'sm danger')))), 'No mailboxes yet.'), mb.el, h('div', { class: 'form-foot' }, btn('Add mailbox', 'plus', act(() => post('mail', 'mailbox_add', mb.values()), 'Add mailbox'), 'primary'))));
        const al = A.fields.grid([{ name: 'source', label: 'Address that forwards', placeholder: 'career@people.example.com', required: true }, { name: 'target', label: 'Forward to', placeholder: 'you@gmail.com', required: true }]);
        el.append(card('Aliases (forwarding)', h('p', { class: 'card-d' }, 'Mail sent to the first address arrives at the second one, for example your normal Gmail inbox.'),
          table(['From', 'Forwards to', ''], d.aliases.map(a => h('tr', {}, h('td', { class: 'cell-main' }, a.source), h('td', {}, a.target), h('td', { class: 'act' }, btn('Remove', 'trash', act(() => post('mail', 'alias_remove', { source: a.source }), 'Remove alias'), 'sm danger')))), 'No aliases yet.'),
          al.el, h('div', { class: 'form-foot' }, btn('Add alias', 'plus', act(() => post('mail', 'alias_add', al.values()), 'Add alias'), 'primary'))));
      },

      /* ---------- settings ---------- */
      async settings(el) {
        const s = await call('mail', 'settings'), r = s.relay;
        const f = A.fields.grid([{ name: 'system_from', label: 'Panel sends as', value: s.system_from, placeholder: 'no-reply@nr.example.com', help: 'Used for sign-in codes and security reports. Its domain should be one you added and published DNS for.' },
          { name: 'system_name', label: 'Display name', value: s.system_name }]);
        const g = A.fields.grid([{ name: 'hostname', label: 'Mail server name', value: s.hostname, placeholder: 'mail.example.com', help: 'Announced to other servers. Needs an A record pointing at this machine.' },
          { name: 'public_ip', label: 'Public IP address', value: s.public_ip, placeholder: '203.0.113.10', help: 'Goes into the SPF record.' }]);
        const rl = A.fields.grid([{ name: 'host', label: 'Smart host', value: r.host, placeholder: 'smtp.example.com', help: 'Leave empty to deliver directly.' }, { name: 'port', label: 'Port', type: 'number', value: r.port },
          { name: 'user', label: 'Username', value: r.user }, { name: 'password', label: 'Password', type: 'password', placeholder: r.password_set ? 'Saved. Type to replace.' : '' }]);
        const save = async () => { const v = rl.values(); A.handle(await post('mail', 'settings_save', { ...f.values(), ...g.values(), relay: v }), 'Mail settings'); };
        el.append(card('Panel mail', f.el), card('Server identity', g.el, h('div', { class: 'form-foot' }, btn('Detect public address', 'search', async () => { const x = await post('mail', 'detect_ip', {}); toast('Detected ' + x.ip); show('settings'); }))),
          card('Smart host (relay)', h('p', { class: 'card-d' }, 'If your provider blocks outgoing port 25 (Oracle Cloud does), send through any SMTP service on port 587 such as Brevo, Mailgun, SES or your own account. Your domain\'s SPF and DKIM records then follow that service\'s instructions.'), rl.el),
          h('div', { class: 'row' }, btn('Save settings', 'save', save, 'primary'), btn('Two-step sign-in', 'shield-check', () => A.go('settings', 'security'))));
      },

      /* ---------- security reports ---------- */
      async reports(el) {
        const r = await call('mail', 'reports');
        if (status.source === 'none') el.append(note('warn', 'Mail is not set up', 'Alerts and reports are sent once a mail server or SMTP service is available.', btn('Open overview', 'server', () => show('overview'), 'sm')));
        const f = A.fields.grid([{ name: 'to', label: 'Send to', value: r.to, placeholder: r.default_to || 'you@gmail.com', help: 'Separate several addresses with commas.', wide: true },
          { name: 'login', label: 'Sign-in alerts', type: 'select', value: r.login, options: [{ value: 'off', label: 'Off' }, { value: 'new', label: 'New address or device only' }, { value: 'all', label: 'Every sign-in' }] },
          { name: 'digest', label: 'Access report', type: 'select', value: r.digest, options: [{ value: 'off', label: 'Off' }, { value: 'weekly', label: 'Weekly' }, { value: 'monthly', label: 'Monthly' }] },
          { name: 'pdf', label: 'Attach the report as PDF', type: 'checkbox', value: r.pdf },
          { name: 'system_logins', label: 'Include SSH and Remote Desktop sign-ins', type: 'checkbox', value: r.system_logins, help: 'Read from the system logs.' }]);
        el.append(card('Subscriptions', f.el, h('div', { class: 'form-foot' }, btn('Save', 'save', async () => { A.handle(await post('mail', 'reports_save', f.values()), 'Security reports'); await show('reports'); }, 'primary'))));
        const days = h('select', { 'aria-label': 'Period' }, [[7, 'Last 7 days'], [30, 'Last 30 days'], [90, 'Last 90 days']].map(([v, l]) => h('option', { value: v }, l)));
        el.append(card('Report now', h('div', { class: 'row' }, days,
          btn('E-mail it', 'mail', async () => { A.handle(await post('mail', 'report_send', { days: days.value }), 'Report'); }),
          btn('Download PDF', 'download', async () => A.saveBlob(await call('mail', 'report_pdf', { days: days.value }), 'access-report.pdf')))));
        el.append(card('Recent panel sign-ins', table(['Time', 'User', 'From', 'Device', 'Method'], r.recent.map(e => h('tr', {}, h('td', { class: 'nowrap' }, when(e.ts)), h('td', {}, e.user), h('td', {}, e.ip, e.new ? badge('', 'warn', 'New') : null), h('td', {}, e.device), h('td', {}, e.method))), 'No sign-ins recorded yet.')));
      },

      /* ---------- queue and log ---------- */
      async logs(el) {
        if (!status.manageable) return el.append(note('warn', 'Not available here', 'The queue and log come from Postfix on Linux.'));
        const q = h('pre', { class: 'out mono' }), lg = h('pre', { class: 'out mono', style: { maxHeight: '28rem' } });
        const load = guard(async () => { q.textContent = (await call('mail', 'queue')).text; lg.textContent = (await call('mail', 'log', { lines: 150 })).text; lg.scrollTop = lg.scrollHeight; });
        el.append(card('Queue', h('p', { class: 'card-d' }, 'Messages waiting to be delivered. "Connection timed out" to port 25 means your provider blocks it: use a smart host.'), q,
          h('div', { class: 'form-foot' }, btn('Refresh', 'refresh', load), btn('Retry deferred mail now', 'play', async () => { await post('mail', 'flush', {}); toast('Retrying'); load(); }))), card('Mail log', lg));
        await load();
      },
    };

    /* ---------- dialogs ---------- */
    async function openMsg(box, row, reload) {
      const m = await call('mail', 'message', { box, key: row.key });
      const att = m.attachments.length ? h('div', { class: 'row' }, m.attachments.map(a => btn(`${a.name} (${A.bytes(a.size)})`, 'download', async () => A.saveBlob(await call('mail', 'attachment', { box, key: row.key, index: a.index }), a.name), 'sm'))) : null;
      modal({ title: m.subject, icon: 'mail', wide: true,
        body: [kv([['From', m.from], ['To', m.to], m.cc ? ['Cc', m.cc] : null, ['Date', when(m.date)], m.auth ? ['Checks', m.auth] : null].filter(Boolean)), m.html_only ? h('p', { class: 'help' }, 'This message is formatted text. Only its text is shown here.') : null,
          h('pre', { class: 'out mono', style: { whiteSpace: 'pre-wrap', maxHeight: '45vh' } }, m.text || '(empty message)'), att],
        actions: [{ label: 'Delete', icon: 'trash', danger: true, onclick: async () => { if (!(await A.confirm({ title: 'Delete this message?', text: 'It is removed from the server.', ok: 'Delete', danger: true }))) return false; await post('mail', 'message_delete', { box, key: row.key }); reload(); } },
          box === 'sent' ? null : { label: 'Reply', icon: 'edit', onclick: () => { draft = { from: box, to: m.from, subject: /^re:/i.test(m.subject) ? m.subject : 'Re: ' + m.subject, body: '\n\n> ' + (m.text || '').split('\n').slice(0, 30).join('\n> ') }; setTimeout(() => show('compose'), 50); } },
          { label: 'Close', primary: true }].filter(Boolean) });
    }
    async function dnsDialog(domain) {
      const body = h('div', { class: 'col' }), draw = r => body.replaceChildren(h('p', { class: 'muted' }, 'Create these at the place that hosts the DNS of ' + domain + '. Changes can take minutes to hours to spread.'),
        table(['', 'Type', 'Name', 'Value', ''], r.records.map(x => h('tr', {}, h('td', {}, x.ok == null ? '' : badge('', x.ok ? 'ok' : 'bad', x.ok ? 'Found' : 'Missing')), h('td', { class: 'cell-main' }, x.type + (x.prio ? ' ' + x.prio : '')),
          h('td', {}, h('code', {}, x.host), h('div', { class: 'help' }, x.note)), h('td', {}, h('code', { style: { wordBreak: 'break-all' } }, x.value)), h('td', { class: 'act' }, btn('Copy', 'copy', () => copy(x.value), 'sm')))), 'No records.'));
      draw(await call('mail', 'dns', { domain }));
      modal({ title: 'DNS records for ' + domain, icon: 'globe', wide: true, body, actions: [{ label: 'Check now', icon: 'refresh', keep: true, onclick: async () => { body.replaceChildren(skeleton(4)); draw(await call('mail', 'dns', { domain, check: '1' })); return false; } }, { label: 'Close', primary: true }] });
    }

    view.append(bar, pane);
    show(cur);
  };
})();
