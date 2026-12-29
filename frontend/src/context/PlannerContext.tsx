import React, { createContext, useState, useEffect, useContext, useCallback, useMemo, useRef } from 'react';
import { MealPlan, ShoppingListItem, ShoppingListRecipe, ShoppingRecipeEntry, Recipe } from '../types';
import { useApp } from './AppContext';
import { getRecipeImage } from '../utils';
import { addWeeks, getCurrentMonday } from '../utils/dates';
import { syncPlan } from '../utils/planSync';
import {
    ApiError,
    getWeekPlans,
    createMealPlan,
    deleteMealPlan,
    generateShoppingList as generateShoppingListService,
    getShoppingList,
    getShoppingRecipes,
    addShoppingRecipes as addShoppingRecipesService,
    removeShoppingRecipe as removeShoppingRecipeService,
    toggleShoppingItem as toggleShoppingItemService,
    createShoppingItem as createShoppingItemService,
    updateShoppingItem as updateShoppingItemService,
    deleteShoppingItem as deleteShoppingItemService,
} from '../services/api';

// --- Draft slot para el planning volátil ---

export interface DraftSlot {
    date: string;
    meal_type: string;
    recipeUuid: string;
    recipeTitle: string;
    recipeImage: string | null;
    recipePrepTime: number | null;
}

// --- Context type ---

interface PlannerContextType {
    weekStart: string;
    // Plans: server state + draft overlay
    serverPlans: MealPlan[];
    draftSlots: Record<string, DraftSlot>; // key: `date|meal_type`
    removedIds: Set<number>;
    hasUnsavedChanges: boolean;
    isLoadingPlans: boolean;
    isSaving: boolean;

    // Shopping
    shoppingList: ShoppingListItem[];
    /** Recetas sumadas a las compras de la semana sin planificarlas. */
    shoppingRecipes: ShoppingListRecipe[];
    isLoadingShoppingList: boolean;
    isGeneratingList: boolean;

    // Week navigation
    canGoBack: boolean;
    canGoForward: boolean;
    goToPreviousWeek: () => void;
    goToNextWeek: () => void;

    // Draft actions (volatile)
    assignRecipe: (date: string, mealType: string, recipe: Recipe) => void;
    removeFromPlan: (date: string, mealType: string) => void;
    savePlan: () => Promise<boolean>;
    discardChanges: () => void;

    // Shopping actions
    generateList: () => Promise<void>;
    fetchShoppingList: () => Promise<void>;
    toggleItem: (id: number, isChecked: boolean) => Promise<void>;
    addShoppingItem: (name: string, quantity?: string, category?: string) => Promise<void>;
    editShoppingItem: (id: number, data: Partial<ShoppingListItem>) => Promise<void>;
    removeShoppingItem: (id: number) => Promise<void>;
    /** Suma recetas a la lista de una semana, que puede no ser la que se está viendo. */
    addRecipesToShopping: (week: string, recipes: ShoppingRecipeEntry[]) => Promise<void>;
    removeShoppingRecipe: (id: number) => Promise<void>;

    // Helpers
    getMergedPlanForSlot: (date: string, mealType: string) => MealPlan | DraftSlot | undefined;
    getPlansForDate: (date: string) => (MealPlan | DraftSlot)[];
    refreshPlans: () => Promise<void>;
    /** Pull to refresh: no vacían la pantalla ni pisan los cambios sin guardar. Si fallan, tiran el error. */
    pullPlans: () => Promise<void>;
    pullShoppingList: () => Promise<void>;
}

const PlannerContext = createContext<PlannerContextType | undefined>(undefined);

// Slot key helper
const slotKey = (date: string, mealType: string) => `${date}|${mealType}`;

export const PlannerProvider = ({ children }: { children: React.ReactNode }) => {
    const { isAuthenticated } = useApp();
    const [weekStart, setWeekStart] = useState(getCurrentMonday());
    const [serverPlans, setServerPlans] = useState<MealPlan[]>([]);
    const [draftSlots, setDraftSlots] = useState<Record<string, DraftSlot>>({});
    const [removedIds, setRemovedIds] = useState<Set<number>>(new Set());
    const [isLoadingPlans, setIsLoadingPlans] = useState(false);
    const [isSaving, setIsSaving] = useState(false);

    const [shoppingList, setShoppingList] = useState<ShoppingListItem[]>([]);
    const [shoppingRecipes, setShoppingRecipes] = useState<ShoppingListRecipe[]>([]);
    const [isLoadingShoppingList, setIsLoadingShoppingList] = useState(false);
    const [isGeneratingList, setIsGeneratingList] = useState(false);

    const currentMonday = getCurrentMonday();
    const maxWeekStart = addWeeks(currentMonday, 3);
    const canGoBack = weekStart > currentMonday;
    const canGoForward = weekStart < maxWeekStart;

    const hasUnsavedChanges = Object.keys(draftSlots).length > 0 || removedIds.size > 0;

    // Las respuestas de un pedido viejo (otra semana, o anterior a guardar) se descartan.
    const plansRequestRef = useRef(0);
    const shoppingRequestRef = useRef(0);
    const weekStartRef = useRef(weekStart);
    weekStartRef.current = weekStart;

    const fetchPlans = useCallback(async () => {
        const requestId = ++plansRequestRef.current;
        setIsLoadingPlans(true);
        try {
            const data = await getWeekPlans(weekStart);
            if (requestId !== plansRequestRef.current) return;
            setServerPlans(data);
            // Clear drafts when loading fresh data
            setDraftSlots({});
            setRemovedIds(new Set());
        } catch (e) {
            if (requestId !== plansRequestRef.current) return;
            console.warn('Error cargando el plan semanal', e);
            setServerPlans([]);
        } finally {
            if (requestId === plansRequestRef.current) setIsLoadingPlans(false);
        }
    }, [weekStart]);

    const pullPlans = useCallback(async () => {
        const requestId = ++plansRequestRef.current;
        try {
            const data = await getWeekPlans(weekStart);
            if (requestId !== plansRequestRef.current) return;
            setServerPlans(data);
            // Lo que ya se borró desde otro lado no hay que volver a borrarlo al guardar.
            const ids = new Set(data.map(p => p.id));
            setRemovedIds(prev => new Set([...prev].filter(id => ids.has(id))));
        } finally {
            // Por si reemplazó a una carga normal que estaba en curso.
            if (requestId === plansRequestRef.current) setIsLoadingPlans(false);
        }
    }, [weekStart]);

    // Plan de la semana: al entrar y al cambiar de semana. Al salir, se limpia todo.
    useEffect(() => {
        if (isAuthenticated) {
            fetchPlans();
        } else {
            setServerPlans([]);
            setDraftSlots({});
            setRemovedIds(new Set());
            setShoppingList([]);
            setShoppingRecipes([]);
            setWeekStart(getCurrentMonday());
        }
    }, [isAuthenticated, fetchPlans]);

    // --- Week navigation ---

    const goToPreviousWeek = useCallback(() => {
        const prev = addWeeks(weekStart, -1);
        if (prev >= currentMonday) setWeekStart(prev);
    }, [weekStart, currentMonday]);

    const goToNextWeek = useCallback(() => {
        const next = addWeeks(weekStart, 1);
        if (next <= maxWeekStart) setWeekStart(next);
    }, [weekStart, maxWeekStart]);

    // --- Draft actions (volatile) ---

    const assignRecipe = useCallback((date: string, mealType: string, recipe: Recipe) => {
        const key = slotKey(date, mealType);
        // If overwriting a server plan, mark it for removal
        const existingServer = serverPlans.find(
            p => p.date === date && p.meal_type === mealType && !removedIds.has(p.id)
        );
        if (existingServer) {
            setRemovedIds(prev => new Set(prev).add(existingServer.id));
        }
        const imageSource = getRecipeImage(recipe);
        setDraftSlots(prev => ({
            ...prev,
            [key]: {
                date,
                meal_type: mealType,
                recipeUuid: recipe.uuid,
                recipeTitle: recipe.title,
                recipeImage: imageSource?.uri || null,
                recipePrepTime: recipe.prep_time || null,
            },
        }));
    }, [serverPlans, removedIds]);

    const removeFromPlan = useCallback((date: string, mealType: string) => {
        const key = slotKey(date, mealType);
        // Check if it's a draft
        if (draftSlots[key]) {
            setDraftSlots(prev => {
                const next = { ...prev };
                delete next[key];
                return next;
            });
            return;
        }
        // It's a server plan — mark for removal
        const serverPlan = serverPlans.find(
            p => p.date === date && p.meal_type === mealType
        );
        if (serverPlan) {
            setRemovedIds(prev => new Set(prev).add(serverPlan.id));
        }
    }, [draftSlots, serverPlans]);

    const discardChanges = useCallback(() => {
        setDraftSlots({});
        setRemovedIds(new Set());
    }, []);

    const savePlan = useCallback(async (): Promise<boolean> => {
        setIsSaving(true);
        try {
            const { ok, deletedIds, created, savedKeys } = await syncPlan({
                serverPlans, draftSlots, removedIds,
                create: slot => createMealPlan({ date: slot.date, meal_type: slot.meal_type, recipe: slot.recipeUuid }),
                remove: async id => {
                    try {
                        await deleteMealPlan(id);
                    } catch (e) {
                        if (!(e instanceof ApiError && e.status === 404)) throw e; // ya no estaba
                    }
                },
            });
            if (ok) {
                await fetchPlans();
                return true;
            }
            // Falló una parte: lo que sí se hizo sale de los pendientes, así reintentar no lo repite.
            const deleted = new Set(deletedIds);
            setServerPlans(prev => [...prev.filter(p => !deleted.has(p.id)), ...created]);
            setRemovedIds(prev => new Set([...prev].filter(id => !deleted.has(id))));
            setDraftSlots(prev => Object.fromEntries(Object.entries(prev).filter(([key]) => !savedKeys.includes(key))));
            // Un pedido que se cortó pudo haberse guardado igual: se mira cómo quedó el backend.
            await pullPlans().catch(() => {});
            return false;
        } catch {
            return false;
        } finally {
            setIsSaving(false);
        }
    }, [serverPlans, removedIds, draftSlots, fetchPlans, pullPlans]);

    // --- Helpers: merged view ---

    const getMergedPlanForSlot = useCallback(
        (date: string, mealType: string): MealPlan | DraftSlot | undefined => {
            const key = slotKey(date, mealType);
            // Draft takes priority
            if (draftSlots[key]) return draftSlots[key];
            // Server plan (if not removed)
            const server = serverPlans.find(
                p => p.date === date && p.meal_type === mealType
            );
            if (server && !removedIds.has(server.id)) return server;
            return undefined;
        },
        [serverPlans, draftSlots, removedIds]
    );

    const getPlansForDate = useCallback(
        (date: string): (MealPlan | DraftSlot)[] => {
            const result: (MealPlan | DraftSlot)[] = [];
            for (const mt of ['breakfast', 'lunch', 'dinner']) {
                const plan = getMergedPlanForSlot(date, mt);
                if (plan) result.push(plan);
            }
            return result;
        },
        [getMergedPlanForSlot]
    );

    // --- Shopping list actions ---

    const fetchShoppingListFn = useCallback(async () => {
        const requestId = ++shoppingRequestRef.current;
        setIsLoadingShoppingList(true);
        try {
            const [items, recipes] = await Promise.all([getShoppingList(weekStart), getShoppingRecipes(weekStart)]);
            if (requestId !== shoppingRequestRef.current) return;
            setShoppingList(items);
            setShoppingRecipes(recipes);
        } catch {
            if (requestId !== shoppingRequestRef.current) return;
            setShoppingList([]);
            setShoppingRecipes([]);
        } finally {
            if (requestId === shoppingRequestRef.current) setIsLoadingShoppingList(false);
        }
    }, [weekStart]);

    const pullShoppingList = useCallback(async () => {
        const requestId = ++shoppingRequestRef.current;
        try {
            const [items, recipes] = await Promise.all([getShoppingList(weekStart), getShoppingRecipes(weekStart)]);
            if (requestId !== shoppingRequestRef.current) return;
            setShoppingList(items);
            setShoppingRecipes(recipes);
        } finally {
            if (requestId === shoppingRequestRef.current) setIsLoadingShoppingList(false);
        }
    }, [weekStart]);

    const generateList = useCallback(async () => {
        setIsGeneratingList(true);
        try {
            const data = await generateShoppingListService(weekStart);
            setShoppingList(data);
        } finally {
            setIsGeneratingList(false);
        }
    }, [weekStart]);

    const toggleItem = useCallback(async (id: number, isChecked: boolean) => {
        setShoppingList(prev =>
            prev.map(item => item.id === id ? { ...item, is_checked: isChecked } : item)
        );
        try {
            await toggleShoppingItemService(id, isChecked);
        } catch {
            setShoppingList(prev =>
                prev.map(item => item.id === id ? { ...item, is_checked: !isChecked } : item)
            );
        }
    }, []);

    const addShoppingItem = useCallback(async (name: string, quantity?: string, category?: string) => {
        // Sin categoría, el backend la deduce (lo que el usuario eligió antes, el caché o la IA).
        const item = await createShoppingItemService({
            week_start: weekStart,
            ingredient_name: name,
            quantity: quantity || '',
            ...(category ? { category } : {}),
        });
        setShoppingList(prev => [...prev, item]);
    }, [weekStart]);

    const editShoppingItem = useCallback(async (id: number, data: Partial<ShoppingListItem>) => {
        const updated = await updateShoppingItemService(id, data);
        setShoppingList(prev => prev.map(item => item.id === id ? updated : item));
    }, []);

    const removeShoppingItem = useCallback(async (id: number) => {
        await deleteShoppingItemService(id);
        setShoppingList(prev => prev.filter(item => item.id !== id));
    }, []);

    /** La respuesta trae la lista entera: reemplaza a lo que se ve, salvo que sea de otra semana. */
    const applyFullList = useCallback((week: string, data: { items: ShoppingListItem[]; recipes: ShoppingListRecipe[] }) => {
        if (week !== weekStartRef.current) return;
        ++shoppingRequestRef.current; // una carga en curso ya quedó vieja
        setIsLoadingShoppingList(false);
        setShoppingList(data.items);
        setShoppingRecipes(data.recipes);
    }, []);

    const addRecipesToShopping = useCallback(async (week: string, recipes: ShoppingRecipeEntry[]) => {
        applyFullList(week, await addShoppingRecipesService(week, recipes));
    }, [applyFullList]);

    const removeShoppingRecipe = useCallback(async (id: number) => {
        applyFullList(weekStart, await removeShoppingRecipeService(id));
    }, [applyFullList, weekStart]);

    const value = useMemo<PlannerContextType>(() => ({
        weekStart, serverPlans, draftSlots, removedIds,
        hasUnsavedChanges, isLoadingPlans, isSaving,
        shoppingList, shoppingRecipes, isLoadingShoppingList, isGeneratingList,
        canGoBack, canGoForward, goToPreviousWeek, goToNextWeek,
        assignRecipe, removeFromPlan, savePlan, discardChanges,
        generateList, fetchShoppingList: fetchShoppingListFn,
        toggleItem, addShoppingItem, editShoppingItem, removeShoppingItem,
        addRecipesToShopping, removeShoppingRecipe,
        getMergedPlanForSlot, getPlansForDate, refreshPlans: fetchPlans,
        pullPlans, pullShoppingList,
    }), [
        weekStart, serverPlans, draftSlots, removedIds, hasUnsavedChanges, isLoadingPlans, isSaving,
        shoppingList, shoppingRecipes, isLoadingShoppingList, isGeneratingList, canGoBack, canGoForward,
        goToPreviousWeek, goToNextWeek, assignRecipe, removeFromPlan, savePlan, discardChanges,
        generateList, fetchShoppingListFn, toggleItem, addShoppingItem, editShoppingItem,
        removeShoppingItem, addRecipesToShopping, removeShoppingRecipe, getMergedPlanForSlot, getPlansForDate, fetchPlans,
        pullPlans, pullShoppingList,
    ]);

    return <PlannerContext.Provider value={value}>{children}</PlannerContext.Provider>;
};

export const usePlanner = () => {
    const context = useContext(PlannerContext);
    if (!context) throw new Error('usePlanner must be used within PlannerProvider');
    return context;
};
