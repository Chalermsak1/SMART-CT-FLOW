// The clinical build (npm run build:clinical) leaves out everything that exists only for demonstration:
// simulation controls, the offline demo, demo accounts and the analyst views. The server refuses the same
// controls when SMARTCT_CLINICAL_MODE is on, so hiding them here is convenience, not the safeguard.
export const CLINICAL = import.meta.env.VITE_CLINICAL_BUILD === 'true';
