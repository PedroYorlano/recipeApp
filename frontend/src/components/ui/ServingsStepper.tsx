import React from 'react';
import { TouchableOpacity, View } from 'react-native';
import { Minus, Plus } from 'lucide-react-native';
import { Text } from './Typography';

/** El máximo que acepta el backend. */
export const MAX_SERVINGS = 100;

/** − 4 + */
export const ServingsStepper = ({ value, onChange }: { value: number; onChange: (value: number) => void }) => (
  <View className="flex-row items-center gap-1 bg-pizca-crema rounded-full p-1">
    <TouchableOpacity
      onPress={() => onChange(Math.max(1, value - 1))}
      className="w-10 h-10 bg-white rounded-full items-center justify-center"
      accessibilityRole="button"
      accessibilityLabel="Menos porciones"
    >
      <Minus size={18} color="#3F3128" strokeWidth={2.6} />
    </TouchableOpacity>
    <Text className="text-base font-extrabold text-pizca-marron min-w-[32px] text-center">{value}</Text>
    <TouchableOpacity
      onPress={() => onChange(Math.min(MAX_SERVINGS, value + 1))}
      className="w-10 h-10 bg-white rounded-full items-center justify-center"
      accessibilityRole="button"
      accessibilityLabel="Más porciones"
    >
      <Plus size={18} color="#3F3128" strokeWidth={2.6} />
    </TouchableOpacity>
  </View>
);
