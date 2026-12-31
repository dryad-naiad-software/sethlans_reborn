// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { WorkerBenchmarkItem } from '../../core/services/worker.service';

const BACKEND_NAMES: Record<string, string> = {
  OPTIX: 'OptiX', CUDA: 'CUDA', HIP: 'HIP', ONEAPI: 'oneAPI', METAL: 'Metal',
};

function backendName(backend: string): string {
  return BACKEND_NAMES[backend.toUpperCase()] ?? backend;
}

/** "fastest" at 1.0 (within rounding), "faster than every online machine" below it, else "N.Nx slower". */
function relativeText(relative: number): string {
  const text = relative.toFixed(1);
  if (text === '1.0') return 'fastest';
  return relative < 1 ? 'faster than every online machine' : `${text}x slower`;
}

/** One line of the machine's details for one device (BM-16). */
export function benchmarkLine(item: WorkerBenchmarkItem): string {
  const name = item.device_name || item.device_key;
  if (!item.settings_reported) return `${name}: speed test settings not reported`;
  if (item.status === 'failed') {
    return `${name}: speed test failed${item.error ? `: ${item.error}` : ''}; takes no Blender renders`;
  }
  if (item.status !== 'done' || item.seconds === null) {
    return `${name}: not run yet; takes no Blender renders`;
  }
  const isCpu = item.device_key === 'cpu';
  let label = name;
  if (isCpu && item.threads !== null) label += `, ${item.threads} threads`;
  else if (!isCpu && item.backend) label += ` (${backendName(item.backend)})`;
  if (item.blender_version) label += `, Blender ${item.blender_version}`;
  const rel = item.relative === null ? '' : ` (${relativeText(item.relative)})`;
  return `${label}: ${item.seconds.toFixed(1)} s${rel}`;
}
