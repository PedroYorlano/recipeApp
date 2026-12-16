import React, { useState } from 'react';
import { Modal, Pressable, ScrollView, TouchableOpacity, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Check, ChevronRight, X } from 'lucide-react-native';
import { Text } from '../ui/Typography';
import { Button } from '../ui/Button';
import { DialogHost } from '../ui/DialogHost';
import { ExploreCard } from '../explore/ExploreCard';
import { PublishRequirement, Recipe } from '../../types';
import { ApiError, publishRecipeService } from '../../services/api';
import { closeDialogOr, getErrorMessage, notify } from '../../utils/dialogs';

const REQUIREMENTS: { key: PublishRequirement; label: string; hint: string }[] = [
  { key: 'image', label: 'Foto', hint: 'Es lo primero que se ve en Explorar.' },
  { key: 'description', label: 'Descripción', hint: 'Una o dos líneas que den ganas de cocinarla.' },
  { key: 'ingredients', label: 'Ingredientes', hint: 'Al menos uno.' },
  { key: 'steps', label: 'Pasos', hint: 'Al menos uno.' },
];

/** Lo mismo que revisa el backend, para mostrarlo antes de intentar. */
const missingFor = (recipe: Recipe): PublishRequirement[] => {
  const missing: PublishRequirement[] = [];
  if (!recipe.image) missing.push('image');
  if (!recipe.description?.trim()) missing.push('description');
  if (!recipe.ingredients?.length) missing.push('ingredients');
  if (!recipe.steps?.length) missing.push('steps');
  return missing;
};

interface Props {
  visible: boolean;
  recipe: Recipe;
  onClose: () => void;
  /** Abre el formulario para completar lo que falta. */
  onEdit: () => void;
  onPublished: (recipe: Recipe) => void;
}

/**
 * Publicar en Explorar: muestra la tarjeta tal cual la van a ver los demás, lo que falta
 * completar y quién la va a poder ver. Recién ahí se publica.
 */
export function PublishSheet({ visible, recipe, onClose, onEdit, onPublished }: Props) {
  const insets = useSafeAreaInsets();
  const [publishing, setPublishing] = useState(false);
  const missing = missingFor(recipe);
  const ready = missing.length === 0;

  const publish = async () => {
    if (!recipe.id) return;
    setPublishing(true);
    try {
      const updated = await publishRecipeService(recipe.id);
      onPublished(updated);
      onClose();
      notify('¡Publicada!', 'Ya aparece en Explorar. Podés sacarla cuando quieras desde el detalle.', undefined, 'success');
    } catch (e) {
      const fromServer = e instanceof ApiError ? (e.body as { missing?: string[] } | null)?.missing : null;
      notify(
        'No pudimos publicarla',
        fromServer?.length ? 'Le falta completar algunas cosas: revisá la lista.' : getErrorMessage(e, 'Probá de nuevo en un rato.'),
        undefined,
        'error',
      );
    } finally {
      setPublishing(false);
    }
  };

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={closeDialogOr(onClose)}>
      <Pressable className="flex-1 bg-black/40" onPress={onClose} accessibilityLabel="Cerrar" />
      <View
        className="bg-pizca-fondo rounded-t-[28px] max-h-[92%]"
        style={{ paddingBottom: Math.max(insets.bottom, 16) + 8 }}
      >
        <View className="flex-row items-center justify-between px-5 pt-4 pb-2">
          <Text className="font-display text-[26px] text-pizca-marron">Publicar en Explorar</Text>
          <TouchableOpacity onPress={onClose} className="w-10 h-10 rounded-full bg-white items-center justify-center" accessibilityLabel="Cerrar">
            <X size={20} color="#3F3128" strokeWidth={2.4} />
          </TouchableOpacity>
        </View>

        <ScrollView contentContainerClassName="px-5 gap-4 pb-2" showsVerticalScrollIndicator={false}>
          <Text className="text-[15px] leading-[21px] text-pizca-texto2">
            Así la van a ver los demás:
          </Text>
          <View className="rounded-[24px] overflow-hidden self-center w-full max-w-[340px]">
            <ExploreCard recipe={{ ...recipe, saved_uuid: null }} height={420} preview />
          </View>

          <View className="bg-white rounded-[20px] p-4 gap-1">
            {REQUIREMENTS.map(req => {
              const ok = !missing.includes(req.key);
              return (
                <TouchableOpacity
                  key={req.key}
                  disabled={ok}
                  onPress={() => { onClose(); onEdit(); }}
                  className="flex-row items-center gap-3 min-h-[44px] py-1"
                  accessibilityRole="button"
                  accessibilityState={{ disabled: ok }}
                  accessibilityLabel={ok ? `${req.label}: listo` : `${req.label}: falta. Completar`}
                >
                  {ok ? (
                    <View className="w-6 h-6 rounded-full bg-pizca-albahaca items-center justify-center">
                      <Check size={14} color="#FFFFFF" strokeWidth={3.2} />
                    </View>
                  ) : (
                    <View className="w-6 h-6 rounded-full border-[1.5px] border-pizca-tomate" />
                  )}
                  <View className="flex-1">
                    <Text className="text-[15px] font-extrabold text-pizca-marron">{req.label}</Text>
                    {ok ? null : <Text className="text-[13px] text-pizca-texto2">{req.hint}</Text>}
                  </View>
                  {ok ? null : (
                    <View className="flex-row items-center">
                      <Text className="text-sm font-extrabold text-pizca-mostaza-texto">Completar</Text>
                      <ChevronRight size={16} color="#7A6500" strokeWidth={2.4} />
                    </View>
                  )}
                </TouchableOpacity>
              );
            })}
          </View>

          <View className="gap-1.5">
            <Text className="text-[14px] leading-[20px] text-pizca-texto2">
              Cualquier persona de Pizca va a poder verla y guardar una copia en su recetario. Se muestra tu usuario
              {recipe.author ? ` (@${recipe.author})` : ''}.
            </Text>
            {recipe.source_domain ? (
              <Text className="text-[14px] leading-[20px] text-pizca-texto2">
                Como la importaste, vamos a mostrar la fuente: {recipe.source_domain}.
              </Text>
            ) : null}
          </View>

          <Button
            title={ready ? 'Publicar' : 'Completá lo que falta'}
            onPress={publish}
            loading={publishing}
            disabled={!ready}
          />
        </ScrollView>
      </View>
      <DialogHost />
    </Modal>
  );
}
