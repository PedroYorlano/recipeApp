import { useEffect, useState } from 'react';
import { ActivityIndicator, Image, TouchableOpacity, View } from 'react-native';
import { Text } from '../../src/components/ui/Typography';
import { useLocalSearchParams, useRouter } from 'expo-router';
import Head from 'expo-router/head';
import { ILLUSTRATIONS, ISOLOGO } from '../../src/constants/brand';
import { RecipeDetailView } from '../../src/components/recipes/RecipeDetailModal';
import { Button } from '../../src/components/ui/Button';
import { useApp } from '../../src/context/AppContext';
import { getSharedRecipeService } from '../../src/services/api';
import { Recipe } from '../../src/types';
import { useSaveSharedRecipe } from '../../src/hooks/useSaveSharedRecipe';
import { notify } from '../../src/utils/dialogs';
import { Bookmark, BookmarkCheck } from 'lucide-react-native';

/**
 * Receta compartida (/receta/<uuid>). Pública: se ve sin sesión.
 * También la usa Ideas para abrir las recetas que sugiere.
 */
export default function SharedRecipePage() {
  const { uuid } = useLocalSearchParams<{ uuid: string }>();
  const { isAuthenticated } = useApp();
  const router = useRouter();
  const [recipe, setRecipe] = useState<Recipe | null>(null);
  const [error, setError] = useState(false);
  const { save, savingUuid } = useSaveSharedRecipe();

  useEffect(() => {
    if (!uuid) return;
    setError(false);
    getSharedRecipeService(uuid)
      .then(setRecipe)
      .catch(() => setError(true));
  }, [uuid, isAuthenticated]);

  const goBack = () => {
    if (router.canGoBack()) router.back();
    else router.replace(isAuthenticated ? '/(tabs)' : '/');
  };

  const handleSave = async () => {
    if (!recipe) return;
    if (recipe.saved_uuid) {
      router.push(`/receta/${recipe.saved_uuid}`);
      return;
    }
    if (!isAuthenticated) {
      // Queda pendiente y se guarda sola apenas entra (app/_layout.tsx).
      await save(recipe);
      router.push('/register');
      return;
    }
    const copy = await save(recipe);
    if (!copy) return;
    setRecipe({ ...recipe, saved_uuid: copy.uuid, saved_count: (recipe.saved_count ?? 0) + 1 });
    notify('Guardada en tu recetario', 'Ya está en tus recetas: podés editarla y sumarla a la semana.', undefined, 'success');
  };

  if (error) {
    return (
      <View className="flex-1 bg-pizca-fondo items-center justify-center px-8 gap-2">
        <Image source={ILLUSTRATIONS.berenjena} style={{ width: 64, height: 68, marginBottom: 12 }} resizeMode="contain" />
        <Text className="font-display text-[28px] text-pizca-marron text-center">No encontramos esta receta</Text>
        <Text className="text-base text-pizca-texto2 text-center mb-6">
          Puede que el link esté mal o que ya no esté compartida.
        </Text>
        <Button title={isAuthenticated ? 'Ir a mis recetas' : 'Conocer Pizca'} onPress={goBack} />
      </View>
    );
  }

  if (!recipe) {
    return (
      <View className="flex-1 bg-pizca-fondo items-center justify-center">
        <ActivityIndicator size="large" color="#BE9F00" />
      </View>
    );
  }

  return (
    <>
      <Head>
        <title>{`${recipe.title} · Pizca`}</title>
      </Head>
      <RecipeDetailView
        recipe={recipe}
        onBack={goBack}
        backIcon="back"
        onRefresh={async () => setRecipe(await getSharedRecipeService(uuid))}
        bottomBar={recipe.is_mine ? undefined : (
          <Button
            variant={recipe.saved_uuid ? 'outline' : 'primary'}
            title={recipe.saved_uuid ? 'Ya está en tu recetario · Ver' : isAuthenticated ? 'Guardar en mi recetario' : 'Guardar en Pizca'}
            icon={recipe.saved_uuid
              ? <BookmarkCheck size={20} color="#3F3128" strokeWidth={2.2} />
              : <Bookmark size={20} color="#3F3128" strokeWidth={2.2} />}
            loading={savingUuid === recipe.uuid}
            onPress={handleSave}
          />
        )}
        brandHeader={
          isAuthenticated ? undefined : (
            <View className="h-16 px-4 pt-3 flex-row items-center justify-between">
              <TouchableOpacity onPress={() => router.replace('/')} className="flex-row items-center gap-2" accessibilityRole="link" accessibilityLabel="Pizca">
                <Image source={ISOLOGO} style={{ width: 35, height: 28 }} resizeMode="contain" />
                <Text className="font-display text-2xl text-pizca-mostaza">PIZCA</Text>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={() => router.push('/login')}
                className="h-10 px-3.5 rounded-[12px] border-[1.5px] border-pizca-marron justify-center"
                accessibilityRole="link"
              >
                <Text className="text-sm font-extrabold text-pizca-marron">Ingresar</Text>
              </TouchableOpacity>
            </View>
          )
        }
        footer={
          isAuthenticated ? null : (
            <View className="bg-pizca-albahaca rounded-[24px] p-[22px] gap-2.5 overflow-hidden">
              <Image source={ILLUSTRATIONS.remolacha} style={{ position: 'absolute', right: -8, top: -6, width: 84, height: 76 }} resizeMode="contain" accessible={false} />
              <Text className="font-display text-[26px] leading-[28px] text-white max-w-[230px]">¿Te gustó esta receta?</Text>
              <Text className="text-[15px] leading-[22px] text-[#E4EDE3]">
                Guardala en tu recetario y sumá las tuyas de TikTok, Instagram o blogs.
              </Text>
              <TouchableOpacity
                onPress={() => router.push('/register')}
                className="mt-1 h-[50px] rounded-[14px] bg-pizca-ambar items-center justify-center"
                accessibilityRole="button"
              >
                <Text className="text-base font-extrabold text-pizca-marron">Crear mi cuenta gratis</Text>
              </TouchableOpacity>
            </View>
          )
        }
      />
    </>
  );
}
