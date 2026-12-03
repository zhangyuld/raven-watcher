import type { GraphEntity } from '@/types/cognition'

/** Resolve graph scope labels using the current persona names. */
export function ownerLabel(owners: string[] | null | undefined, personas: readonly { id: string; name: string }[] = []): string {
  if (owners == null) return '待补齐'
  if (!owners.length) return '通用'
  return owners.map(id => personas.find(person => person.id === id)?.name ?? id).join('、')
}

/** Format the same entity identity in lists, details and pickers. */
export function entityLabel(entity: Pick<GraphEntity, 'name' | 'entity_type' | 'scope_owners'>, personas?: readonly { id: string; name: string }[]): string {
  return [entity.name, entity.entity_type, ownerLabel(entity.scope_owners, personas)].join(' · ')
}
