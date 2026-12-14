/** 纸与透明棋盘格在两套主题中同色。深格也不透出下层画布，否则暗色主题下会盖过图。 */
export const PAPER = 'var(--color-paper)'
export const PAPER_CHECKER = 'var(--color-paper-checker)'
export const TRANSPARENT_PAPER = `repeating-conic-gradient(${PAPER_CHECKER} 0% 25%, ${PAPER} 0% 50%) 0 0 / 12px 12px`
