// Contoh data untuk preview di Remotion Studio (npm run studio). Data asli dibuat oleh Python.
import type {Chunk, Scene, VideoProps} from './types';

const chunksOf = (text: string, hl: string[] = [], dur = 3): Chunk[] => {
	const words = text.split(' ');
	const step = (dur - 0.4) / words.length;
	const out: Chunk[] = [];
	for (let i = 0; i < words.length; i += 3) {
		const part = words.slice(i, i + 3);
		out.push({
			start: 0.1 + i * step,
			end: 0.1 + (i + part.length) * step,
			words: part.map((w, k) => ({
				text: w,
				start: 0.1 + (i + k) * step,
				end: 0.1 + (i + k + 1) * step,
				hl: hl.includes(w.replace(/[^\p{L}\p{N}]/gu, '').toLowerCase()),
			})),
		});
	}
	return out;
};

const base: Pick<Scene, 'image' | 'motion' | 'asset' | 'assetStyle' | 'text' | 'subtext' | 'items' | 'times'> = {
	image: null,
	motion: 'zoom_in',
	asset: null,
	assetStyle: 'hero',
	text: '',
	subtext: '',
	items: [],
	times: [],
};

const scenes: Omit<Scene, 'index' | 'start'>[] = [
	{...base, layout: 'statement', duration: 3, text: 'Kopi enak tanpa ribet', chunks: chunksOf('Pagi-pagi butuh kopi enak, tapi nggak sempat ke kafe?', ['kopi', 'enak'])},
	{
		...base,
		layout: 'list',
		duration: 4,
		text: 'Kenapa cold brew',
		items: [
			{icon: '🧊', label: 'Lebih halus'},
			{icon: '⚡', label: 'Tahan lama'},
			{icon: '🌱', label: 'Rendah asam'},
		],
		times: [0.8, 1.9, 3.0],
		chunks: chunksOf('Cold brew itu lebih halus, tahan lama, dan rendah asam.', ['halus', 'asam'], 4),
	},
	{...base, layout: 'stat', duration: 3, text: '67%', subtext: 'lebih rendah asam', chunks: chunksOf('Kadar asamnya bisa enam puluh tujuh persen lebih rendah.', ['rendah'])},
	{...base, layout: 'illustration', duration: 3, text: 'Tips', motion: 'pan_left', chunks: chunksOf('Simpan di kulkas, tinggal tuang kapan saja.', ['kulkas'])},
	{...base, layout: 'cta', duration: 3.5, text: 'Cobain sekarang', subtext: 'Link di bio 👇', chunks: chunksOf('Penasaran? Cek link di bio dan cobain sendiri!', ['link'], 3.5)},
];

let t = 0;
export const sampleProps: VideoProps = {
	fps: 30,
	duration: scenes.reduce((a, s) => a + s.duration, 0),
	brand: '@kopikita',
	palette: {bg: '#14101f', accent: '#ff6b4a', highlight: '#ffd166'},
	scenes: scenes.map((s, index) => {
		const out = {...s, index, start: t} as Scene;
		t += s.duration;
		return out;
	}),
};
