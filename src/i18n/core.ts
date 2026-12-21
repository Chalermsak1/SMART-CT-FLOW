// Language state shared by the provider, the switch and every translated component.
import { createContext, useCallback, useContext } from 'react';
import { messages } from './messages';
import type { MessageKey } from './messages';

export type Lang = 'th' | 'en';
export type Vars = Record<string, string | number>;

export const STORAGE_KEY = 'smartct.lang';

/** Saved choice, else Thai for a Thai browser, else English. */
export function initialLang(): Lang {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === 'th' || saved === 'en') return saved;
  } catch {
    // storage blocked: fall through to the browser language
  }
  return typeof navigator !== 'undefined' && navigator.language?.toLowerCase().startsWith('th') ? 'th' : 'en';
}

export function format(text: string, vars?: Vars): string {
  if (!vars) return text;
  return text.replace(/\{(\w+)\}/g, (whole, name: string) => (name in vars ? String(vars[name]) : whole));
}

export interface LangState {
  lang: Lang;
  setLang: (l: Lang) => void;
}

export const LangContext = createContext<LangState>({ lang: 'en', setLang: () => undefined });

/** Without a LanguageProvider (unit tests, analyst screens) this returns English. */
export function useT() {
  const { lang, setLang } = useContext(LangContext);
  const t = useCallback((key: MessageKey, vars?: Vars) => format(messages[key][lang], vars), [lang]);
  return { t, lang, setLang };
}
