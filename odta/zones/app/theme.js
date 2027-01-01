// Astryx's neutral theme with our colours and hairline rules. Blue rises and rose falls: the pair
// stays apart for colour-blind readers, unlike green and red.
import {defineTheme} from '@astryxdesign/core/theme';
import {neutralTheme} from '@astryxdesign/theme-neutral';

export const colors = {
  ground: '#1a0f1f',
  raised: '#271a2e',
  line: '#46344f',
  soft: '#c9b8d6',
  up: '#2c9fd6',
  down: '#e8607e',
  mark: '#f2c879',
};
const same = value => [value, value];

export const theme = defineTheme({
  name: 'zone-desk',
  extends: neutralTheme,
  tokens: {
    '--color-background-body': same(colors.ground),
    '--color-background-surface': same(colors.ground),
    '--color-background-card': same(colors.ground),
    '--color-background-muted': same(colors.raised),
    '--color-background-popover': same(colors.raised),
    '--color-border': same(colors.line),
    '--color-border-control': same('#846e90'),
    '--color-border-emphasized': same('#846e90'),
    '--color-text-primary': same('#ffffff'),
    '--color-text-secondary': same(colors.soft),
    '--color-accent': same('#ffffff'),
    '--size-element-lg': '44px', // easy to tap on a phone
  },
});
