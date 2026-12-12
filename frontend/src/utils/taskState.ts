/**
 * Pure async-task synchronization state transitions (M-03).
 *
 * Ensures:
 * 1. Filtered views (statusFilter !== "") in TasksView never overwrite global active task counts.
 * 2. Fast-completing tasks and background tasks finishing while on library view both trigger
 *    library & selectedDetail refresh reliably.
 * 3. No React state updater ever executes cross-component side effects.
 */

export function isTaskActiveStatus(status: string): boolean {
  return status === "pending" || status === "running";
}

export function countActiveTasks(items: ReadonlyArray<{ status: string }>): number {
  let count = 0;
  for (const item of items) {
    if (isTaskActiveStatus(item.status)) {
      count += 1;
    }
  }
  return count;
}

export interface GlobalActiveCountTransition {
  nextCount: number;
  becameIdle: boolean;
}

/**
 * Compute transition from previous global active task count to the latest authoritative count.
 */
export function computeActiveTaskTransition(
  prevCount: number,
  rawNextCount: number,
): GlobalActiveCountTransition {
  const nextCount = Math.max(0, rawNextCount);
  return {
    nextCount,
    becameIdle: prevCount > 0 && nextCount === 0,
  };
}

/**
 * Determine whether TasksView should publish its local active count to global App state.
 * Only unfiltered listings represent the global active task population.
 */
export function shouldPublishGlobalActiveCount(statusFilter: string): boolean {
  return statusFilter.trim() === "";
}
