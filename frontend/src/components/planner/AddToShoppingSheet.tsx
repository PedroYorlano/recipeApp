import React, { useEffect, useMemo, useState } from 'react';
import { Modal, Pressable, TouchableOpacity, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { X } from 'lucide-react-native';
import { Text } from '../ui/Typography';
import { Button } from '../ui/Button';
import { DialogHost } from '../ui/DialogHost';
import { MAX_SERVINGS, ServingsStepper } from '../ui/ServingsStepper';
import { Recipe } from '../../types';
import { usePlanner } from '../../context/PlannerContext';
import { addWeeks, formatWeekSpan, getCurrentMonday } from '../../utils/dates';
import { closeDialogOr, getErrorMessage, notify } from '../../utils/dialogs';

const WEEK_NAMES = ['Esta semana', 'La próxima', 'En 2 semanas', 'En 3 semanas'];

interface Props {
  visible: boolean;
  recipe: Recipe;
  /** Las porciones elegidas en el detalle. */
  initialServings: number;
  onClose: () => void;
}

/** Hoja para sumar los ingredientes de una receta a las compras de una semana, sin planificarla. */
export function AddToShoppingSheet({ visible, recipe, initialServings, onClose }: Props) {
  const insets = useSafeAreaInsets();
  const { addRecipesToShopping } = usePlanner();
  const weeks = useMemo(() => {
    const monday = getCurrentMonday();
    return WEEK_NAMES.map((name, i) => ({ name, start: addWeeks(monday, i) }));
  }, [visible]); // eslint-disable-line react-hooks/exhaustive-deps

  const [week, setWeek] = useState(weeks[0].start);
  const [servings, setServings] = useState(initialServings);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!visible) return;
    setWeek(weeks[0].start);
    setServings(Math.min(initialServings, MAX_SERVINGS));
  }, [visible, weeks, initialServings]);

  const handleAdd = async () => {
    if (!recipe.uuid || saving) return;
    setSaving(true);
    try {
      await addRecipesToShopping(week, [{ recipe: recipe.uuid, servings }]);
      notify('Listo', `Sumamos los ingredientes de "${recipe.title}" a tus compras de la semana ${formatWeekSpan(week)}`);
      onClose();
    } catch (e) {
      notify('Error', getErrorMessage(e, 'No pudimos sumarla a tus compras.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={closeDialogOr(onClose)}>
      <Pressable className="flex-1 bg-[#3F3128]/45" onPress={onClose} accessibilityLabel="Cerrar" />
      <View className="bg-pizca-fondo rounded-t-[28px] px-5 pt-5 gap-5" style={{ paddingBottom: Math.max(insets.bottom, 16) + 8 }}>
        <View className="flex-row items-center justify-between">
          <Text className="font-display text-[26px] text-pizca-marron">Agregar a compras</Text>
          <TouchableOpacity onPress={onClose} className="w-10 h-10 rounded-full bg-white items-center justify-center" accessibilityLabel="Cerrar">
            <X size={20} color="#3F3128" strokeWidth={2.4} />
          </TouchableOpacity>
        </View>
        <Text className="text-[15px] text-pizca-texto2 -mt-3" numberOfLines={1}>{recipe.title}</Text>

        <View className="flex-row items-center justify-between gap-3">
          <Text className="flex-1 text-[13px] font-extrabold text-pizca-marron">{recipe.servings ? 'Porciones' : 'Cuántas veces la hacés'}</Text>
          <ServingsStepper value={servings} onChange={setServings} />
        </View>

        <View className="gap-2" accessibilityRole="radiogroup" accessibilityLabel="Semana">
          <Text className="text-[13px] font-extrabold text-pizca-marron">Para la lista de</Text>
          {weeks.map(({ name, start }) => {
            const active = start === week;
            return (
              <TouchableOpacity
                key={start}
                onPress={() => setWeek(start)}
                className={`flex-row items-center gap-3 px-3.5 py-2.5 rounded-[16px] bg-white border-[1.5px] ${active ? 'border-pizca-mostaza' : 'border-pizca-linea'}`}
                accessibilityRole="radio"
                accessibilityState={{ checked: active }}
              >
                <View className="flex-1">
                  <Text className="text-[15px] font-extrabold text-pizca-marron">{name}</Text>
                  <Text className="text-xs font-bold text-pizca-texto2">{formatWeekSpan(start)}</Text>
                </View>
                <View className={`w-[22px] h-[22px] rounded-full items-center justify-center border-[1.5px] ${active ? 'border-pizca-mostaza' : 'border-pizca-linea'}`}>
                  {active ? <View className="w-3 h-3 rounded-full bg-pizca-mostaza" /> : null}
                </View>
              </TouchableOpacity>
            );
          })}
        </View>

        <Button variant="cook" title="Agregar" loading={saving} onPress={handleAdd} />
      </View>
      <DialogHost />
    </Modal>
  );
}
