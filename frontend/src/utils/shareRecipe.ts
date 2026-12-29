import { Platform, Share } from 'react-native';
import { getShareUrl } from '../constants';
import { notify } from './dialogs';

/** Comparte el link de una receta (hoja del sistema, o copia al portapapeles en la web de escritorio). */
export async function shareRecipeLink(recipe: { uuid: string; title: string }) {
  const link = getShareUrl(recipe.uuid);
  try {
    if (Platform.OS === 'web' && typeof navigator !== 'undefined' && !navigator.share) {
      await navigator.clipboard.writeText(link);
      notify('Link copiado', 'Pegalo donde quieras compartir la receta.');
      return;
    }
    await Share.share({ message: `¡Mirá esta receta de ${recipe.title}!\n${link}` });
  } catch (error) {
    console.error(error);
  }
}
