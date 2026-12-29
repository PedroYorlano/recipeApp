import type { MealPlan } from '../types';

interface Slot { date: string; meal_type: string; recipeUuid: string }

interface PlanSyncInput<S extends Slot> {
    serverPlans: MealPlan[];
    draftSlots: Record<string, S>;
    removedIds: Iterable<number>;
    create: (slot: S) => Promise<MealPlan>;
    /** Tiene que resolver bien si el plan ya no existe. */
    remove: (id: number) => Promise<void>;
}

export interface PlanSyncResult {
    ok: boolean;
    /** Lo que quedó hecho aunque algo haya fallado: reintentar no lo tiene que repetir. */
    deletedIds: number[];
    created: MealPlan[];
    savedKeys: string[];
}

/**
 * Lleva al backend los cambios del plan. Se puede reintentar: un intento cortado a la mitad pudo
 * haber dejado cosas hechas, así que se compara con lo que ya hay en cada lugar.
 */
export const syncPlan = async <S extends Slot>(
    { serverPlans, draftSlots, removedIds, create, remove }: PlanSyncInput<S>,
): Promise<PlanSyncResult> => {
    const toDelete = new Set(removedIds);
    const savedKeys: string[] = [];
    const toCreate: [string, S][] = [];

    for (const [key, slot] of Object.entries(draftSlots)) {
        const current = serverPlans.find(
            p => p.date === slot.date && p.meal_type === slot.meal_type && !toDelete.has(p.id),
        );
        if (current?.recipe_detail?.uuid === slot.recipeUuid) {
            savedKeys.push(key); // ya se había guardado
            continue;
        }
        if (current) toDelete.add(current.id); // cada lugar admite una sola receta
        toCreate.push([key, slot]);
    }

    const ids = [...toDelete];
    const deletes = await Promise.allSettled(ids.map(remove));
    const deletedIds = ids.filter((_, i) => deletes[i].status === 'fulfilled');
    // Sin borrar lo viejo, crear en el mismo lugar daría error.
    if (deletedIds.length < ids.length) return { ok: false, deletedIds, created: [], savedKeys };

    const creates = await Promise.allSettled(toCreate.map(([, slot]) => create(slot)));
    const created: MealPlan[] = [];
    creates.forEach((result, i) => {
        if (result.status !== 'fulfilled') return;
        created.push(result.value);
        savedKeys.push(toCreate[i][0]);
    });
    return { ok: created.length === toCreate.length, deletedIds, created, savedKeys };
};
