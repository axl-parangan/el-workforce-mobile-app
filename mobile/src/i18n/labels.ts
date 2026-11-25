/**
 * User-facing terminology (display only).
 *
 * The app calls the stored `worker` role "WorkForce" and the stored `leadhand`
 * role "Crew Leader". Internal identifiers (role values, API fields, routes,
 * capabilities, TypeScript names) are NOT renamed: only what the user reads
 * comes from here. Change a term here and it changes everywhere.
 */

export const TERMS = {
  /** The stored `worker` role, shown to users. */
  workforce: 'WorkForce',
  workforcePlural: 'WorkForce members',
  /** The stored `leadhand` role, shown to users. */
  crewLeader: 'Crew Leader',
  crewLeaderPlural: 'Crew Leaders',
  crewLeaderPossessive: "Crew Leader's",
} as const;

/** "1 Crew Leader" / "2 Crew Leaders" style helper for counted nouns. */
export function countOf(count: number, singular: string, plural: string): string {
  return `${count} ${count === 1 ? singular : plural}`;
}
