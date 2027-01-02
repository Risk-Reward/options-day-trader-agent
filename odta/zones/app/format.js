export const number = (n, digits = 2) => n == null ? 'not known'
  : Number(n).toLocaleString('en-IN', {minimumFractionDigits: digits, maximumFractionDigits: digits});
export const percent = n => n == null ? 'not known'
  : `${n > 0 ? '+' : n < 0 ? '−' : ''}${number(Math.abs(n))}%`;
export const tone = n => n > 0 ? 'rise' : n < 0 ? 'fall' : '';
// The name used in links and file names
export const plain = symbol => symbol.replace(/&/g, '_');
export const word = trend => trend > 0 ? 'Up' : trend < 0 ? 'Down' : 'Not clear yet';
