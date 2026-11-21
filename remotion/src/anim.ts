import {createContext, useContext} from 'react';
import {Easing, interpolate, spring, useCurrentFrame, useVideoConfig} from 'remotion';

export const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;

/**
 * Info scene yang sedang digambar. Layer scene mulai sedikit SEBELUM suaranya (untuk transisi),
 * jadi `offset` = selisih frame antara awal layer dan awal suara.
 */
export const SceneCtx = createContext({offset: 0, frames: 1, index: 0, duration: 1});

/** Detik relatif terhadap awal suara scene (bisa negatif saat transisi masuk). */
export const useT = (): number => {
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	const {offset} = useContext(SceneCtx);
	return (frame - offset) / fps;
};

type SpringCfg = {damping?: number; stiffness?: number; mass?: number};

/** Pegas 0 → 1 yang mulai pada detik `delay`. */
export const springAt = (t: number, fps: number, delay = 0, config: SpringCfg = {}): number =>
	spring({
		frame: Math.round((t - delay) * fps),
		fps,
		config: {damping: 14, stiffness: 150, mass: 0.7, ...config},
	});

/** 0 → 1 halus antara detik `from` dan `to`. */
export const ease = (t: number, from: number, to: number, fn = Easing.out(Easing.cubic)): number =>
	interpolate(t, [from, Math.max(to, from + 0.001)], [0, 1], {...clamp, easing: fn});

export const hexToRgb = (hex: string): [number, number, number] => {
	const h = hex.replace('#', '');
	const n = parseInt(h.length === 3 ? h.split('').map((c) => c + c).join('') : h, 16);
	return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
};

export const rgba = (hex: string, a: number): string => {
	const [r, g, b] = hexToRgb(hex);
	return `rgba(${r}, ${g}, ${b}, ${a})`;
};

/** Warna teks yang terbaca di atas warna `hex`. */
export const ink = (hex: string): string => {
	const [r, g, b] = hexToRgb(hex).map((v) => {
		const c = v / 255;
		return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
	});
	return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.45 ? '#111111' : '#ffffff';
};

/** Ukuran kotak yang muat di maxW x maxH dengan rasio w:h (maks. diperbesar 2.5x). */
export const fitBox = (w: number, h: number, maxW: number, maxH: number): {w: number; h: number} => {
	const s = Math.min(maxW / Math.max(w, 1), maxH / Math.max(h, 1), 2.5);
	return {w: Math.round(w * s), h: Math.round(h * s)};
};

export const useScene = () => useContext(SceneCtx);
