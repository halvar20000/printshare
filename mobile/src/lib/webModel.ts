// What to do with a file the user downloaded on a website inside the app (Thingiverse): a model file goes to the
// prepare screen as it is, a zip ("Download all files") is unpacked on the phone and its model files are offered.
// Pure functions on bytes (checked with node against fflate-built zips, STL/OBJ/STEP samples and Thingiverse URLs).
import { unzipSync } from "fflate";

export const SLICEABLE = [".stl", ".3mf", ".obj", ".step", ".stp"];
export const MAX_DOWNLOAD = 150 * 1024 * 1024;

const ext = (name: string) => (name.match(/\.[^./\\]+$/)?.[0] ?? "").toLowerCase();
export const isSliceable = (name: string) => SLICEABLE.includes(ext(name));
const isZipBytes = (b: Uint8Array) => b.length >= 4 && b[0] === 0x50 && b[1] === 0x4b && b[2] === 0x03 && b[3] === 0x04;

/** An archive with model files, not a model: .zip, or zip bytes under a name that isn't a 3MF (3MF is a zip too). */
export function isArchive(name: string, head: Uint8Array): boolean {
  if (ext(name) === ".zip") return true;
  return !isSliceable(name) && isZipBytes(head);
}

/** Model type from the content when the name says nothing (e.g. "download"): ASCII/binary STL, OBJ, STEP. */
export function sniffExtension(b: Uint8Array): string | null {
  const head = String.fromCharCode(...b.subarray(0, 256)).replace(/^﻿/, "");
  if (/^ISO-10303-21/.test(head)) return ".step";
  if (/^\s*solid[ \r\n]/.test(head) && /facet|endsolid/.test(String.fromCharCode(...b.subarray(0, 2048)))) return ".stl";
  if (b.length >= 84) {
    const n = b[80] | (b[81] << 8) | (b[82] << 16) | (b[83] << 24);
    if (n > 0 && 84 + n * 50 === b.length) return ".stl";
  }
  if (/^(#.*\r?\n|\s*\r?\n)*(v|vn|vt|o|g|mtllib) /m.test(head) && !/[\x00-\x08]/.test(head)) return ".obj";
  return null;
}

export type ModelEntry = { name: string; path: string; data: Uint8Array };

/** Model files of a zip: macOS metadata and hidden files skipped, sorted with 3MF first, then by name. */
export function modelsInZip(zip: Uint8Array): ModelEntry[] {
  const out = unzipSync(zip, {
    filter: f => !/(^|\/)(__MACOSX|\.)/.test(f.name) && isSliceable(f.name) && f.originalSize <= MAX_DOWNLOAD,
  });
  return Object.entries(out)
    .map(([path, data]) => ({ path, name: path.split("/").pop()!, data }))
    .sort((a, b) => Number(ext(b.name) === ".3mf") - Number(ext(a.name) === ".3mf") || a.path.localeCompare(b.path));
}

// ---------------------------------------------------------------- Thingiverse addresses
export const THINGIVERSE_HOME = "https://www.thingiverse.com/";
export const thingiverseThingId = (url?: string | null) =>
  (url ?? "").match(/^https:\/\/(?:www\.)?thingiverse\.com\/thing:(\d+)/)?.[1] ?? null;
/** The website's own "Download all files" address of a thing. */
export const thingiverseZipUrl = (id: string) => `https://www.thingiverse.com/thing:${id}/zip`;

/** Navigations in the Thingiverse WebView that are file downloads (Android's WebView can't save them itself). */
export function isThingiverseDownload(url: string): boolean {
  if (/^blob:https:\/\/(www\.)?thingiverse\.com\//.test(url)) return true;
  if (!/^https:\/\/([a-z0-9-]+\.)*thingiverse\.com\//i.test(url)) return false;
  if (/thingiverse\.com\/download:\d+/i.test(url)) return true;
  if (/thingiverse\.com\/thing:\d+\/zip/i.test(url)) return true;
  if (/api\.thingiverse\.com\/files\/\d+\/download/i.test(url)) return true;
  const path = url.split(/[?#]/)[0];
  if (/\.(stl|3mf|obj|step|stp|zip)$/i.test(path)) return true;
  // the file CDN, except pictures (opening an image in full size is not a download)
  return /^https:\/\/cdn\.thingiverse\.com\//i.test(url) && !/\.(jpe?g|png|gif|webp|svg|avif)$/i.test(path);
}
