import { useCallback, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { useApp } from '../context/AppContext';
import { saveSharedRecipeService } from '../services/api';
import { Recipe } from '../types';
import { getErrorMessage, notify } from '../utils/dialogs';

/** Receta que alguien quiso guardar sin sesión; se guarda en app/_layout.tsx después del login. */
export const PENDING_SAVE_KEY = 'pendingSaveRecipeUuid';

/**
 * "Guardar en mi recetario" (feed de Explorar y página de una receta compartida).
 * Devuelve la copia, o null si no se pudo. Sin sesión deja la receta pendiente y devuelve null.
 */
export function useSaveSharedRecipe() {
  const { isAuthenticated, fetchRecipes } = useApp();
  const [savingUuid, setSavingUuid] = useState<string | null>(null);

  const save = useCallback(async (recipe: Recipe): Promise<Recipe | null> => {
    if (!isAuthenticated) {
      await AsyncStorage.setItem(PENDING_SAVE_KEY, recipe.uuid).catch(() => {});
      return null;
    }
    setSavingUuid(recipe.uuid);
    try {
      const copy = await saveSharedRecipeService(recipe.uuid);
      fetchRecipes(); // que aparezca en "Mis recetas"
      return copy;
    } catch (e) {
      notify('Error', getErrorMessage(e, 'No pudimos guardar la receta.'), undefined, 'error');
      return null;
    } finally {
      setSavingUuid(null);
    }
  }, [isAuthenticated, fetchRecipes]);

  return { save, savingUuid };
}
