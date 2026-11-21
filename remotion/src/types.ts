// Bentuk data yang dikirim oleh Python (agents/timeline.py) lewat --props.
// Waktu di dalam scene RELATIF terhadap awal suara scene itu (detik).

export type Word = {text: string; start: number; end: number; hl: boolean};
export type Chunk = {start: number; end: number; words: Word[]};

export type Item = {icon: string; label: string};

export type Layout = 'illustration' | 'animation' | 'asset' | 'statement' | 'list' | 'stat' | 'cta';
export type Motion = 'zoom_in' | 'zoom_out' | 'pan_left' | 'pan_right' | 'pan_up' | 'pan_down';
export type AssetStyle = 'hero' | 'phone' | 'full' | 'card' | 'logo';

export type Asset = {
	src: string; // relatif terhadap folder media/ proyek (staticFile)
	kind: 'image' | 'video';
	w: number;
	h: number;
	alpha: boolean; // PNG dengan latar transparan
	duration: number; // detik (video)
};

export type Scene = {
	index: number;
	start: number; // detik, global (awal suara scene)
	duration: number; // detik
	chunks: Chunk[];
	layout: Layout;
	image: string | null; // ilustrasi AI (staticFile), null = latar gradasi
	video?: string | null; // klip animasi 2D buatan FFmpeg (layout 'animation')
	motion: Motion;
	asset: Asset | null;
	assetStyle: AssetStyle;
	text: string;
	subtext: string;
	items: Item[];
	times: number[]; // kapan tiap item list muncul (relatif scene)
};

export type Palette = {bg: string; accent: string; highlight: string};

export type VideoProps = {
	fps: number;
	duration: number;
	brand: string;
	palette: Palette;
	timing?: {lead: number; trans: number}; // frame, sama dengan config.py
	scenes: Scene[];
};
