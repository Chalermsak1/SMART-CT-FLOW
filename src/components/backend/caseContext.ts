import { createContext, useContext } from 'react';

export type CaseKind = 'transfer' | 'emergency';
export interface CaseApi {
  openCase: (kind: CaseKind, id: number) => void;
}

export const CaseContext = createContext<CaseApi | null>(null);

/** Open a patient's case (readiness card, timeline, audit). Null outside a CaseProvider: hide the "Open case" button. */
export const useCase = () => useContext(CaseContext);
