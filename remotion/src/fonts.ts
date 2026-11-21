import {loadFont as loadJakarta} from '@remotion/google-fonts/PlusJakartaSans';
import {loadFont as loadBricolage} from '@remotion/google-fonts/BricolageGrotesque';

// Plus Jakarta Sans (karya desainer Indonesia) untuk caption & teks; Bricolage Grotesque untuk judul besar.
const jakarta = loadJakarta('normal', {weights: ['500', '700', '800'], subsets: ['latin']});
const bricolage = loadBricolage('normal', {weights: ['700', '800'], subsets: ['latin']});

const EMOJI = '"Segoe UI Emoji", "Apple Color Emoji", "Noto Color Emoji"';

export const BODY = `${jakarta.fontFamily}, ${EMOJI}, sans-serif`;
export const DISPLAY = `${bricolage.fontFamily}, ${jakarta.fontFamily}, ${EMOJI}, sans-serif`;
