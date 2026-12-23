import { createHmac, randomBytes } from 'node:crypto';

/**
 * Living Regina is open to anyone, so nothing here may point to a home or a person. What the server sends must be safe to copy:
 * limits on scraping (nginx) only slow a copy down.
 *  - permits on homes: neighbourhood, week and price band, at a point about 330 m coarse; no address, number, contractor or exact date
 *  - groups placed only by a mailing address (which can be a home) are left out: adapters/community/halo.ts
 *  - residents: 200 m squares, small ones blank (density/build.py)
 */
const SALT = process.env.ID_SALT || randomBytes(32).toString('hex');
/** A stable id that cannot be turned back into the permit or registration number it came from. */
export const opaque = (s: string) => createHmac('sha256', SALT).update(s).digest('hex').slice(0, 14);

/** The middle of a cell about 330 m on a side: many homes share each one. */
export const coarse = (lat: number, lon: number) => {
  const a = 0.003, o = 0.0047;
  return { lat: +((Math.floor(lat / a) + 0.5) * a).toFixed(4), lon: +((Math.floor(lon / o) + 0.5) * o).toFixed(5) };
};

const BANDS: [number, string][] = [[10e3, 'under $10,000'], [25e3, '$10,000 to $25,000'], [50e3, '$25,000 to $50,000'], [100e3, '$50,000 to $100,000'], [250e3, '$100,000 to $250,000'], [500e3, '$250,000 to $500,000'], [1e6, '$500,000 to $1 million']];
export const band = (v: number) => (v > 0 ? (BANDS.find(([m]) => v < m)?.[1] ?? 'over $1 million') : undefined);

/** Noon on the Monday of the week (Regina is UTC-6 all year). */
export const weekOf = (t: number) => {
  const d = new Date(t - 6 * 3600e3);
  d.setUTCHours(0, 0, 0, 0);
  return d.getTime() - ((d.getUTCDay() + 6) % 7) * 864e5 + 18 * 3600e3;
};
