import React, { memo } from 'react';
import { ActivityIndicator, Image, TouchableOpacity, View } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { Bookmark, BookmarkCheck, Share as ShareIcon } from 'lucide-react-native';
import { Text } from '../ui/Typography';
import { RecipeCover } from '../brand/RecipeCover';
import { ICONS } from '../../constants/brand';
import { Recipe } from '../../types';
import { getRecipeImage } from '../../utils';

interface Props {
  recipe: Recipe;
  /** Alto de la tarjeta (en el feed, el de la pantalla). */
  height: number;
  /** Espacio libre abajo (la barra de pestañas flota encima). */
  bottomInset?: number;
  onOpen?: (recipe: Recipe) => void;
  onSave?: (recipe: Recipe) => void;
  onShare?: (recipe: Recipe) => void;
  saving?: boolean;
  /** Vista previa al publicar: sin acciones. */
  preview?: boolean;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** Una receta de Explorar a pantalla completa: foto, lo justo para antojarse y Guardar. */
export const ExploreCard = memo(function ExploreCard({
  recipe, height, bottomInset = 0, onOpen, onSave, onShare, saving, preview,
}: Props) {
  const saved = !!recipe.saved_uuid;
  const ingredients = recipe.ingredients?.length ?? 0;
  const chips = [
    recipe.prep_time ? `${recipe.prep_time} min` : null,
    recipe.servings ? plural(recipe.servings, 'porción', 'porciones') : null,
    ingredients ? plural(ingredients, 'ingrediente', 'ingredientes') : null,
  ].filter(Boolean) as string[];

  return (
    <View style={{ height }} className="w-full bg-pizca-marron overflow-hidden">
      <TouchableOpacity
        activeOpacity={0.95}
        disabled={preview || !onOpen}
        onPress={() => onOpen?.(recipe)}
        className="absolute inset-0"
        accessibilityRole="button"
        accessibilityLabel={`Ver la receta de ${recipe.title}`}
      >
        <RecipeCover source={getRecipeImage(recipe)} seed={recipe.uuid} illustrationSize={140} className="absolute inset-0" />
        <LinearGradient
          colors={['rgba(63,49,40,0)', 'rgba(63,49,40,0.55)', 'rgba(33,25,20,0.92)']}
          locations={[0.35, 0.65, 1]}
          style={{ position: 'absolute', left: 0, right: 0, top: 0, bottom: 0 }}
          pointerEvents="none"
        />
      </TouchableOpacity>

      <View
        className="absolute left-0 right-0 bottom-0 flex-row items-end gap-3 px-5"
        style={{ paddingBottom: bottomInset + 20 }}
        pointerEvents="box-none"
      >
        {/* Lo que se lee */}
        <View className="flex-1 gap-2" pointerEvents="none">
          {recipe.author ? (
            <Text className="text-sm font-extrabold text-pizca-ambar">@{recipe.author}</Text>
          ) : null}
          <Text className="font-display text-[34px] leading-[36px] text-white" numberOfLines={3}>
            {recipe.title}
          </Text>
          {recipe.description ? (
            <Text className="text-[15px] leading-[21px] text-[#F3E9D8]" numberOfLines={2}>{recipe.description}</Text>
          ) : null}
          {chips.length ? (
            <View className="flex-row flex-wrap gap-1.5 mt-0.5">
              {chips.map(chip => (
                <View key={chip} className="px-2.5 py-1 rounded-full bg-white/20">
                  <Text className="text-xs font-extrabold text-white">{chip}</Text>
                </View>
              ))}
            </View>
          ) : null}
          {recipe.source_domain ? (
            <Text className="text-xs font-bold text-[#D9CBB5]">Fuente: {recipe.source_domain}</Text>
          ) : null}
        </View>

        {/* Acciones */}
        {preview ? null : (
          <View className="items-center gap-4 pb-1">
            <ActionButton
              label={saved ? 'Ya está en tu recetario' : 'Guardar en mi recetario'}
              onPress={() => onSave?.(recipe)}
              caption={recipe.saved_count ? String(recipe.saved_count) : 'Guardar'}
              active={saved}
            >
              {saving ? <ActivityIndicator color="#3F3128" /> : saved
                ? <BookmarkCheck size={24} color="#FFFFFF" strokeWidth={2.2} />
                : <Bookmark size={24} color="#3F3128" strokeWidth={2.2} />}
            </ActionButton>
            <ActionButton label="Compartir" caption="Compartir" onPress={() => onShare?.(recipe)}>
              <ShareIcon size={22} color="#3F3128" strokeWidth={2.2} />
            </ActionButton>
            <ActionButton label="Ver receta" caption="Ver" onPress={() => onOpen?.(recipe)}>
              <Image source={ICONS.pasos} style={{ width: 22, height: 22 }} />
            </ActionButton>
          </View>
        )}
      </View>

    </View>
  );
});

const ActionButton = ({ children, caption, label, onPress, active }: {
  children: React.ReactNode; caption: string; label: string; onPress: () => void; active?: boolean;
}) => (
  <TouchableOpacity onPress={onPress} className="items-center gap-1" accessibilityRole="button" accessibilityLabel={label} hitSlop={6}>
    <View className={`w-[52px] h-[52px] rounded-full items-center justify-center ${active ? 'bg-pizca-albahaca' : 'bg-white'}`}>
      {children}
    </View>
    <Text className="text-xs font-extrabold text-white">{caption}</Text>
  </TouchableOpacity>
);
