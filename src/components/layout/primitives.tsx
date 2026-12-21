import { X } from 'lucide-react';
import { useT } from '../../i18n';
import type { LucideIcon } from 'lucide-react';
import { useEffect, useId, useRef } from 'react';
import type { ReactNode } from 'react';
import { cn } from '../../lib/format';

// ── Card ─────────────────────────────────────────────────────────────────────

export function Card({ className, children, as: Tag = 'section', ...rest }: { className?: string; children: ReactNode; as?: 'section' | 'div' | 'article'; 'aria-label'?: string }) {
  return (
    <Tag className={cn('card min-w-0', className)} {...rest}>
      {children}
    </Tag>
  );
}

export function CardHeader({
  icon: Icon,
  title,
  thai,
  subtitle,
  right,
  tone = 'primary',
  className,
}: {
  icon?: LucideIcon;
  title: ReactNode;
  thai?: string;
  subtitle?: ReactNode;
  right?: ReactNode;
  tone?: 'primary' | 'teal' | 'danger' | 'warning' | 'success' | 'neutral';
  className?: string;
}) {
  const toneCls = {
    primary: 'bg-primary/10 text-primary',
    teal: 'bg-teal/10 text-teal',
    danger: 'bg-danger/10 text-danger',
    warning: 'bg-warning/10 text-warning',
    success: 'bg-success/10 text-success',
    neutral: 'bg-black/[0.05] text-ink-2',
  }[tone];
  const { lang } = useT();
  return (
    <div className={cn('flex items-start justify-between gap-3', className)}>
      <div className="flex min-w-0 items-start gap-3">
        {Icon && (
          <span className={cn('mt-0.5 grid h-9 w-9 shrink-0 place-items-center rounded-xl', toneCls)}>
            <Icon className="h-[18px] w-[18px]" strokeWidth={2} aria-hidden />
          </span>
        )}
        <div className="min-w-0">
          <h2 className="text-[15px] font-semibold leading-tight tracking-[-0.01em] text-ink">
            {thai && lang === 'th' ? (
              <>
                <span className="thai">{thai}</span>
                <span lang="en" className="ml-2 text-[13px] font-normal text-muted">
                  {title}
                </span>
              </>
            ) : (
              <>
                {title}
                {thai && (
                  <span lang="th" className="thai ml-2 text-[13px] font-normal text-muted">
                    {thai}
                  </span>
                )}
              </>
            )}
          </h2>
          {subtitle && <p className="mt-0.5 text-[12.5px] leading-snug text-muted">{subtitle}</p>}
        </div>
      </div>
      {right && <div className="flex shrink-0 items-center gap-2">{right}</div>}
    </div>
  );
}

// ── Badge / pill ─────────────────────────────────────────────────────────────

export type Tone = 'neutral' | 'primary' | 'teal' | 'success' | 'warning' | 'danger' | 'progress' | 'done' | 'pending' | 'warn';

const TONE: Record<Tone, string> = {
  neutral: 'bg-black/[0.04] text-ink-2 ring-black/[0.06]',
  primary: 'bg-primary/[0.08] text-primary-strong ring-primary/20',
  progress: 'bg-primary/[0.08] text-primary-strong ring-primary/20',
  teal: 'bg-teal/[0.09] text-cyan-800 ring-teal/20',
  success: 'bg-success/[0.09] text-emerald-800 ring-success/20',
  done: 'bg-success/[0.09] text-emerald-800 ring-success/20',
  warning: 'bg-warning/[0.1] text-amber-800 ring-warning/25',
  warn: 'bg-warning/[0.1] text-amber-800 ring-warning/25',
  pending: 'bg-warning/[0.08] text-amber-800 ring-warning/20',
  danger: 'bg-danger/[0.08] text-red-700 ring-danger/20',
};

export function Badge({ tone = 'neutral', icon: Icon, children, className, title }: { tone?: Tone; icon?: LucideIcon; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={cn('inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11.5px] font-medium ring-1 ring-inset', TONE[tone], className)}>
      {Icon && <Icon className="h-3 w-3" strokeWidth={2.25} aria-hidden />}
      {children}
    </span>
  );
}

export function StatusDot({ tone = 'success', pulse = false, className }: { tone?: 'success' | 'warning' | 'danger' | 'primary' | 'neutral'; pulse?: boolean; className?: string }) {
  const c = { success: 'bg-success', warning: 'bg-warning', danger: 'bg-danger', primary: 'bg-primary', neutral: 'bg-subtle' }[tone];
  return (
    <span className={cn('relative inline-flex h-2 w-2', className)} aria-hidden>
      {pulse && <span className={cn('absolute inset-0 rounded-full opacity-60 animate-ping', c)} />}
      <span className={cn('relative inline-flex h-2 w-2 rounded-full', c)} />
    </span>
  );
}

// ── Segmented control ────────────────────────────────────────────────────────

export function Segmented<T extends string | number>({
  value,
  options,
  onChange,
  label,
  size = 'md',
  className,
  full = false,
}: {
  value: T;
  options: { value: T; label: ReactNode; icon?: LucideIcon; title?: string }[];
  onChange: (v: T) => void;
  label: string;
  size?: 'sm' | 'md';
  className?: string;
  full?: boolean;
}) {
  return (
    <div role="radiogroup" aria-label={label} className={cn('inline-flex max-w-full flex-wrap rounded-[11px] bg-black/[0.05] p-[3px]', full && 'flex w-full', className)}>
      {options.map((o) => {
        const active = o.value === value;
        const Icon = o.icon;
        return (
          <button
            key={String(o.value)}
            type="button"
            role="radio"
            aria-checked={active}
            title={o.title}
            onClick={() => onChange(o.value)}
            className={cn(
              'inline-flex items-center justify-center gap-1.5 rounded-[9px] font-medium transition-all duration-200',
              size === 'sm' ? 'px-2.5 py-1 text-[12px]' : 'px-3 py-1.5 text-[13px]',
              full && 'flex-1',
              active ? 'bg-white text-ink shadow-[0_1px_3px_rgba(0,0,0,0.12),0_0_0_0.5px_rgba(0,0,0,0.04)]' : 'text-muted hover:text-ink',
            )}
          >
            {Icon && <Icon className="h-3.5 w-3.5" aria-hidden />}
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

// ── Toggle switch ────────────────────────────────────────────────────────────

export function Toggle({ checked, onChange, label, description, icon: Icon }: { checked: boolean; onChange: (v: boolean) => void; label: string; description?: ReactNode; icon?: LucideIcon }) {
  const id = useId();
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="flex min-w-0 items-start gap-2.5">
        {Icon && (
          <span className={cn('mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-lg transition-colors duration-200', checked ? 'bg-primary/10 text-primary' : 'bg-black/[0.05] text-subtle')}>
            <Icon className="h-4 w-4" aria-hidden />
          </span>
        )}
        <div className="min-w-0">
          <label htmlFor={id} className="block cursor-pointer text-[13.5px] font-medium text-ink">
            {label}
          </label>
          {description && <p className="mt-0.5 text-[12px] leading-snug text-muted">{description}</p>}
        </div>
      </div>
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={cn('relative mt-0.5 inline-flex h-[26px] w-[44px] shrink-0 items-center rounded-full outline-ink transition-colors duration-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink', checked ? 'bg-success' : 'bg-black/[0.14]')}
      >
        <span className={cn('inline-block h-[22px] w-[22px] rounded-full bg-white shadow-[0_2px_4px_rgba(0,0,0,0.2)] transition-transform duration-200', checked ? 'translate-x-[20px]' : 'translate-x-[2px]')} />
        <span className="sr-only">{checked ? 'On' : 'Off'}</span>
      </button>
    </div>
  );
}

// ── Slider ───────────────────────────────────────────────────────────────────

export function Slider({ label, value, min, max, step = 1, onChange, unit, hint }: { label: string; value: number; min: number; max: number; step?: number; onChange: (v: number) => void; unit?: string; hint?: ReactNode }) {
  const id = useId();
  const fill = ((value - min) / (max - min)) * 100;
  return (
    <div>
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="text-[13.5px] font-medium text-ink">
          {label}
        </label>
        <span className="num text-[15px] font-semibold text-ink">
          {value}
          {unit && <span className="ml-1 text-[12px] font-normal text-muted">{unit}</span>}
        </span>
      </div>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="range"
        style={{ ['--fill' as string]: `${fill}%` }}
      />
      <div className="num mt-1 flex justify-between text-[11px] text-subtle">
        <span>{min}</span>
        {hint && <span className="text-muted">{hint}</span>}
        <span>{max}</span>
      </div>
    </div>
  );
}

// ── Progress bar ─────────────────────────────────────────────────────────────

export function Progress({ value, tone = 'primary', className, label }: { value: number; tone?: 'primary' | 'teal' | 'success' | 'warning' | 'danger'; className?: string; label?: string }) {
  const c = { primary: 'bg-primary', teal: 'bg-teal', success: 'bg-success', warning: 'bg-warning', danger: 'bg-danger' }[tone];
  const v = Math.max(0, Math.min(1, value));
  return (
    <div className={cn('h-1.5 w-full overflow-hidden rounded-full bg-black/[0.06]', className)} role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(v * 100)}>
      <div className={cn('h-full rounded-full transition-[width] duration-300 ease-out', c)} style={{ width: `${v * 100}%` }} />
    </div>
  );
}

// ── Buttons ──────────────────────────────────────────────────────────────────

export function Button({
  children,
  onClick,
  variant = 'secondary',
  icon: Icon,
  disabled,
  className,
  title,
  size = 'md',
  type = 'button',
  ariaLabel,
}: {
  children?: ReactNode;
  onClick?: () => void;
  variant?: 'primary' | 'secondary' | 'danger' | 'ghost';
  icon?: LucideIcon;
  disabled?: boolean;
  className?: string;
  title?: string;
  size?: 'sm' | 'md' | 'lg';
  type?: 'button' | 'submit';
  ariaLabel?: string;
}) {
  const v = {
    primary: 'bg-primary text-white outline-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink shadow-[0_1px_2px_rgba(0,0,0,0.12),inset_0_1px_0_rgba(255,255,255,0.15)] hover:bg-primary-strong',
    secondary: 'bg-white text-ink ring-1 ring-inset ring-black/[0.1] shadow-[0_1px_2px_rgba(0,0,0,0.05)] hover:bg-black/[0.03]',
    danger: 'bg-danger text-white outline-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink shadow-[0_6px_16px_-6px_rgba(220,38,38,0.6),inset_0_1px_0_rgba(255,255,255,0.18)] hover:bg-red-700',
    ghost: 'text-ink-2 hover:bg-black/[0.05]',
  }[variant];
  const s = { sm: 'h-8 px-2.5 text-[12.5px] rounded-[9px]', md: 'h-9 px-3.5 text-[13px] rounded-[10px]', lg: 'h-10 px-4 text-[14px] rounded-[12px]' }[size];
  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      title={title}
      aria-label={ariaLabel}
      className={cn('inline-flex select-none items-center justify-center gap-1.5 font-semibold transition-[background-color,color,box-shadow,transform,opacity] duration-150 active:scale-[0.98] disabled:opacity-45 disabled:active:scale-100', v, s, className)}
    >
      {Icon && <Icon className={size === 'sm' ? 'h-3.5 w-3.5' : 'h-4 w-4'} strokeWidth={2.25} aria-hidden />}
      {children}
    </button>
  );
}

// ── Modal ────────────────────────────────────────────────────────────────────

export function Modal({ open, onClose, title, children, footer, labelledBy, wide = false }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; footer?: ReactNode; labelledBy?: string; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  const fallbackId = useId();
  const titleId = labelledBy ?? fallbackId;
  useEffect(() => {
    closeRef.current = onClose;
  });
  useEffect(() => {
    if (!open) return;
    const prev = document.activeElement as HTMLElement | null;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeRef.current();
      if (e.key === 'Tab' && ref.current) {
        const f = ref.current.querySelectorAll<HTMLElement>('button:not([disabled]), [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
        if (!f.length) return;
        const first = f[0];
        const last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener('keydown', onKey);
    // Initial focus — unless the user (or a test) has already focused something inside the dialog.
    const t = window.setTimeout(() => {
      if (ref.current && !ref.current.contains(document.activeElement)) ref.current.querySelector<HTMLElement>('[data-autofocus]')?.focus();
    }, 30);
    return () => {
      document.removeEventListener('keydown', onKey);
      window.clearTimeout(t);
      prev?.focus?.();
    };
  }, [open]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-slate-900/30 backdrop-blur-[6px] animate-fade-up" onClick={onClose} aria-hidden />
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className={cn('relative flex max-h-[92vh] w-full flex-col overflow-hidden rounded-[24px] border border-black/[0.06] bg-white shadow-(--shadow-float) animate-fade-up', wide ? 'max-w-[880px]' : 'max-w-[560px]')}
      >
        <div className="flex items-start justify-between gap-4 border-b border-black/[0.06] px-6 py-4">
          <div id={titleId} className="min-w-0">
            {title}
          </div>
          <button type="button" onClick={onClose} className="grid h-8 w-8 place-items-center rounded-full bg-black/[0.05] text-muted transition-colors hover:bg-black/[0.08] hover:text-ink" aria-label="Close dialog">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-6 py-5">{children}</div>
        {footer && <div className="flex items-center justify-end gap-2 border-t border-black/[0.06] bg-canvas/60 px-6 py-4">{footer}</div>}
      </div>
    </div>
  );
}

// ── Synthetic data note ──────────────────────────────────────────────────────

export function SyntheticTag({ className, children = 'Synthetic data' }: { className?: string; children?: ReactNode }) {
  return (
    <span className={cn('inline-flex items-center gap-1 rounded-full bg-violet-50 px-2 py-0.5 text-[11px] font-medium text-violet-700 ring-1 ring-inset ring-violet-600/15', className)}>
      <span className="h-1.5 w-1.5 rounded-full bg-violet-500" aria-hidden />
      {children}
    </span>
  );
}

export function Stat({ label, value, unit, sub, className }: { label: ReactNode; value: ReactNode; unit?: string; sub?: ReactNode; className?: string }) {
  return (
    <div className={className}>
      <div className="text-[11.5px] font-medium text-muted">{label}</div>
      <div className="num mt-0.5 text-[17px] font-semibold tracking-[-0.01em] text-ink">
        {value}
        {unit && <span className="ml-0.5 text-[12px] font-medium text-muted">{unit}</span>}
      </div>
      {sub && <div className="mt-0.5 text-[11.5px] text-subtle">{sub}</div>}
    </div>
  );
}
