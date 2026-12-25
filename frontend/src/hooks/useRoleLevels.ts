import { useMemo } from "react"
import { useQuery } from "@tanstack/react-query"
import { getRoles } from "@/lib/api"
import { normaliseRoles } from "@/dashboard/userRoles"

/**
 * Role seniority, as the server publishes it.
 *
 * The console used to keep its own copy of the level table in `violations/lifecycle.ts`, which
 * meant a level changed on the server silently left the console offering an action the API then
 * refused. There is one table, in `app/core/roles.py`, and it reaches the console through the
 * catalogue the API serves.
 *
 * `known` is false until that catalogue answers: a screen that has no ranks to compare must not
 * guess one, and it says so rather than ranking roles at level zero.
 */
export interface RoleLevels {
  levels: Record<string, number>
  levelOf: (role: string | undefined) => number | null
  known: boolean
}

export function useRoleLevels(): RoleLevels {
  // The same query key the users screen uses, so the catalogue is fetched once for the console.
  const query = useQuery({
    queryKey: ["roles"],
    queryFn: getRoles,
    staleTime: 300_000,
    retry: false,
  })
  return useMemo(() => {
    const levels: Record<string, number> = {}
    for (const role of normaliseRoles(query.data)) {
      if (typeof role.level === "number") levels[role.key] = role.level
    }
    return {
      levels,
      known: Object.keys(levels).length > 0,
      levelOf: (role: string | undefined) => {
        if (!role) return null
        const level = levels[role]
        return typeof level === "number" ? level : null
      },
    }
  }, [query.data])
}
