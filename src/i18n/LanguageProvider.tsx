import { Languages } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { LangContext, STORAGE_KEY, initialLang, useT } from './core';
import type { Lang } from './core';

export function LanguageProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(initialLang);
  const setLang = useCallback((l: Lang) => {
    setLangState(l);
    try {
      localStorage.setItem(STORAGE_KEY, l);
    } catch {
      // not persisted; still switches for this visit
    }
  }, []);
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);
  const value = useMemo(() => ({ lang, setLang }), [lang, setLang]);
  return <LangContext.Provider value={value}>{children}</LangContext.Provider>;
}

/** Header button that switches to the other language; labelled in the language it switches to. */
export function LanguageSwitch({ className }: { className?: string }) {
  const { lang, setLang } = useT();
  const next: Lang = lang === 'th' ? 'en' : 'th';
  return (
    <button
      type="button"
      lang={next}
      onClick={() => setLang(next)}
      className={
        className ??
        'inline-flex h-8 items-center gap-1.5 rounded-full bg-black/[0.05] px-3 text-[12.5px] font-semibold text-ink transition-colors hover:bg-black/[0.08]'
      }
    >
      <Languages className="h-3.5 w-3.5" aria-hidden />
      {next === 'th' ? 'ภาษาไทย' : 'English'}
    </button>
  );
}
