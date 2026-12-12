/**
 * Module-level open modal stack for stacked desktop dialogs (M-04).
 * Ensures Escape key and backdrop dismissal only close the topmost modal
 * and assigns strictly increasing z-index layers (capped below toasts at z-index: 200).
 */

interface ModalEntry {
  id: number;
  layer: number;
}

let nextModalId = 1;
const openModalStack: ModalEntry[] = [];

export function allocateModalId(): number {
  return nextModalId++;
}

export function pushModal(id: number): number {
  const existingIdx = openModalStack.findIndex((entry) => entry.id === id);
  if (existingIdx !== -1) {
    openModalStack.splice(existingIdx, 1);
  }
  const prevTopLayer =
    openModalStack.length > 0 ? openModalStack[openModalStack.length - 1].layer : 0;
  const layer = prevTopLayer + 1;
  openModalStack.push({ id, layer });
  return layer;
}

export function removeModal(id: number): void {
  const idx = openModalStack.findIndex((entry) => entry.id === id);
  if (idx !== -1) {
    openModalStack.splice(idx, 1);
  }
}

export function isTopModal(id: number): boolean {
  return openModalStack.length > 0 && openModalStack[openModalStack.length - 1].id === id;
}

export function getModalLayer(id: number): number {
  const entry = openModalStack.find((e) => e.id === id);
  return entry ? entry.layer : 0;
}

export function getOpenModalStackSnapshot(): readonly number[] {
  return openModalStack.map((e) => e.id);
}

export function resetModalStackForTesting(): void {
  openModalStack.length = 0;
  nextModalId = 1;
}
