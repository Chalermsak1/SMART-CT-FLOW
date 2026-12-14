import { createContext, useContext } from 'react';

export type ToastTone = 'info' | 'success' | 'warning' | 'critical';

export interface ToastItem {
  id: number;
  tone: ToastTone;
  title: string;
  message?: string;
}

export interface ToastApi {
  push: (t: Omit<ToastItem, 'id'>) => void;
}

export const ToastContext = createContext<ToastApi>({ push: () => undefined });

export const useToast = () => useContext(ToastContext);
