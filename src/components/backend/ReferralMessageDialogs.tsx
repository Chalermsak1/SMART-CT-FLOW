import { ClipboardCopy, FileSearch, Save, Send } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { Channel, FactKey, ReplyPreview } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { useT } from '../../i18n';
import { Button, Modal } from '../layout/primitives';
import { channelLabel, factLabel, valueText } from './caseFormat';

const FACT_KEYS: FactKey[] = ['prev_contrast_reaction', 'kidney_risk', 'egfr', 'iv_line', 'weight', 'outside_imaging'];
const SEND_CHANNELS: Channel[] = ['line', 'phone', 'radio', 'paper', 'moph_refer'];
const field = 'mt-1 w-full rounded-lg border border-black/10 bg-white px-2.5 py-1.5 text-[12.5px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40';
const lbl = 'text-[11.5px] font-medium text-ink';
const errText = (e: unknown) => (e instanceof ApiError ? e.message : String(e));

interface Props {
  tr: { id: number; code: string };
  open: boolean;
  onClose: () => void;
}

/** The message with what the CT team needs, built by the server from the department's rules; a person sends it. */
export function SendMessageDialog({ tr, open, onClose }: Props) {
  const { t } = useT();
  const be = useBackend();
  const toast = useToast();
  const ids = { text: useId(), chan: useId() };
  const box = useRef<HTMLTextAreaElement>(null);
  const [message, setMessage] = useState('');
  const [channel, setChannel] = useState<Channel>('line');
  const [note, setNote] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    api.referralMessage(tr.id).then((m) => !cancelled && setMessage(m.message), (e) => !cancelled && setErr(errText(e)));
    return () => {
      cancelled = true;
    };
  }, [open, tr.id]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(message);
      setNote(t('msg.copied'));
    } catch {
      box.current?.focus();
      box.current?.setSelectionRange(0, message.length);
      setNote(t('msg.copyFailed'));
    }
  };
  const markSent = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.markMessageSent(tr.id, channel);
      toast.push({ tone: 'success', title: t('msg.markedSent', { code: tr.code }) });
      await be.refresh();
      onClose();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      wide
      title={<h2 className="text-[16px] font-semibold text-ink">{t('msg.sendTitle', { code: tr.code })}</h2>}
      footer={
        <>
          <div className="mr-auto">
            <label htmlFor={ids.chan} className={lbl}>
              {t('msg.sentVia')}
            </label>
            <select id={ids.chan} className={field} value={channel} onChange={(e) => setChannel(e.target.value as Channel)}>
              {SEND_CHANNELS.map((c) => (
                <option key={c} value={c}>
                  {channelLabel(t, c)}
                </option>
              ))}
            </select>
          </div>
          <Button variant="primary" icon={Send} onClick={() => void markSent()} disabled={busy || !message}>
            {t('msg.markSent')}
          </Button>
        </>
      }
    >
      <p className="text-[12.5px] text-ink-2">{t('msg.sendHelp')}</p>
      <label htmlFor={ids.text} className={`mt-3 block ${lbl}`}>
        {t('msg.text')}
      </label>
      <textarea ref={box} id={ids.text} readOnly rows={14} className={`${field} font-mono text-[12.5px] leading-relaxed`} value={message} />
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button size="sm" variant="secondary" icon={ClipboardCopy} onClick={() => void copy()} disabled={!message}>
          {t('msg.copy')}
        </Button>
        {note && (
          <p role="status" className="text-[12px] text-ink-2">
            {note}
          </p>
        )}
      </div>
      {err && (
        <p role="alert" className="mt-2 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
    </Modal>
  );
}

/** Paste the referring hospital's reply: read by fixed rules on the server, each item confirmed by a person. */
export function PasteReplyDialog({ tr, open, onClose }: Props) {
  const { t } = useT();
  const be = useBackend();
  const toast = useToast();
  const id = useId();
  const [text, setText] = useState('');
  const [read, setRead] = useState<ReplyPreview | null>(null);
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const preview = async () => {
    setBusy(true);
    setErr(null);
    setRead(null);
    try {
      const p = await api.previewReply(tr.id, text);
      setRead(p);
      const done = new Set<string>(p.already_checked ?? []);
      const on = new Set<string>(FACT_KEYS.filter((k) => p.fields[k] != null && !done.has(k)));
      if (p.departed) on.add('departed');
      setTicked(on);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const save = async () => {
    const keys = FACT_KEYS.filter((k) => ticked.has(k));
    if (!keys.length && !ticked.has('departed')) return setErr(t('msg.nothingChecked'));
    setBusy(true);
    setErr(null);
    try {
      const out = await api.saveReply(tr.id, text, keys, ticked.has('departed'));
      toast.push({ tone: 'success', title: t('msg.saved', { code: tr.code, n: out.saved.length }) });
      await be.refresh();
      onClose();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const toggle = (k: string) => {
    const next = new Set(ticked);
    if (next.has(k)) next.delete(k);
    else next.add(k);
    setTicked(next);
  };

  const done = new Set<string>(read?.already_checked ?? []);
  const rows: { key: string; label: string; value: string | null; locked: boolean }[] = read
    ? [
        { key: 'departed', label: t('msg.departed'), value: read.departed, locked: false },
        ...FACT_KEYS.map((k) => ({ key: k, label: factLabel(t, k), value: valueText(t, k, read.fields[k] ?? null), locked: done.has(k) })),
      ]
    : [];

  return (
    <Modal
      open={open}
      onClose={onClose}
      wide
      title={<h2 className="text-[16px] font-semibold text-ink">{t('msg.pasteTitle', { code: tr.code })}</h2>}
      footer={
        read ? (
          <Button variant="primary" icon={Save} onClick={() => void save()} disabled={busy}>
            {t('msg.confirmSave')}
          </Button>
        ) : undefined
      }
    >
      <p className="text-[12.5px] text-ink-2">{t('msg.pasteHelp')}</p>
      <label htmlFor={id} className={`mt-3 block ${lbl}`}>
        {t('msg.replyText')}
      </label>
      <textarea
        id={id}
        rows={9}
        maxLength={4000}
        className={`${field} font-mono`}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          setRead(null);
        }}
      />
      <div className="mt-2">
        <Button size="sm" variant="secondary" icon={FileSearch} onClick={() => void preview()} disabled={busy || !text.trim()}>
          {t('msg.read')}
        </Button>
      </div>
      {err && (
        <p role="alert" className="mt-2 rounded-lg bg-red-50 px-3 py-2 text-[12px] font-medium text-red-800">
          {err}
        </p>
      )}
      {read && (
        <>
          <table className="mt-3 w-full table-fixed text-left text-[12.5px]">
            <thead>
              <tr className="text-[11.5px] text-muted">
                <th scope="col" className="w-[38%] py-1 font-medium">
                  {t('msg.item')}
                </th>
                <th scope="col" className="py-1 font-medium">
                  {t('msg.readValue')}
                </th>
                <th scope="col" className="w-20 py-1 text-right font-medium">
                  {t('msg.save')}
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-black/[0.06]">
              {rows.map((r) => (
                <tr key={r.key}>
                  <th scope="row" className="py-1.5 pr-2 font-medium text-ink">
                    {r.label}
                  </th>
                  <td className="break-words py-1.5 pr-2 text-ink-2">
                    {r.value ?? <span className="italic text-muted">{t('msg.notRead')}</span>}
                    {r.locked && <span className="mt-0.5 block text-[11.5px] italic text-muted">{t('msg.alreadyChecked')}</span>}
                  </td>
                  <td className="py-1.5 text-right">
                    <input type="checkbox" aria-label={t('msg.use', { item: r.label })} checked={ticked.has(r.key)} disabled={r.value == null || r.locked} onChange={() => toggle(r.key)} className="h-4 w-4" />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-[11.5px] text-muted">{t('msg.reportedNote')}</p>
        </>
      )}
    </Modal>
  );
}
