import React, { useState, useEffect, useRef } from 'react';
import { useDebouncedValue } from '../../hooks/useDebouncedValue';
import { View, Modal, TouchableOpacity, FlatList, ActivityIndicator, Pressable } from 'react-native';
import { Text, TextInput } from '../ui/Typography';
import { getRecipesService } from '../../services/api';
import { getRecipeImage } from '../../utils';
import { Recipe } from '../../types';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Check, Search, X } from 'lucide-react-native';
import { RecipeCover } from '../brand/RecipeCover';
import { recipeMeta } from '../recipes/RecipeCard';
import { DialogHost } from '../ui/DialogHost';
import { Button } from '../ui/Button';
import { ServingsStepper } from '../ui/ServingsStepper';
import { closeDialogOr, notify } from '../../utils/dialogs';

interface Props {
    visible: boolean;
    onClose: () => void;
    /** Elegir una sola: se toca y listo. */
    onSelect?: (recipe: Recipe) => void;
    /** Si está, se marcan varias y se confirman juntas. `servings` es null si van las de cada receta. */
    onSelectMany?: (recipes: Recipe[], servings: number | null) => Promise<void>;
}

/** Lo que acepta el backend de una vez. */
const MAX_SELECTED = 30;

export function RecipePickerModal({ visible, onClose, onSelect, onSelectMany }: Props) {
    // Lista propia: la del Inicio depende de sus filtros (categoría, favoritos) y está paginada.
    const [search, setSearch] = useState('');
    const [recipes, setRecipes] = useState<Recipe[]>([]);
    const [nextCursor, setNextCursor] = useState<string | null>(null);
    const [loading, setLoading] = useState(false);
    const [loadingMore, setLoadingMore] = useState(false);
    const [selected, setSelected] = useState<Recipe[]>([]);
    const [servings, setServings] = useState<number | null>(null);
    const [saving, setSaving] = useState(false);
    const insets = useSafeAreaInsets();
    const requestId = useRef(0);
    const debouncedSearch = useDebouncedValue(search.trim(), 300);

    useEffect(() => {
        if (!visible) return;
        const id = ++requestId.current;
        (async () => {
            setLoading(true);
            try {
                const data = await getRecipesService(null, debouncedSearch || undefined);
                if (id !== requestId.current) return; // llegó tarde, hay una búsqueda más nueva
                setRecipes(data.results);
                setNextCursor(data.next);
            } catch {
                if (id === requestId.current) setRecipes([]);
            } finally {
                if (id === requestId.current) setLoading(false);
            }
        })();
    }, [visible, debouncedSearch]);

    const loadMore = async () => {
        if (!nextCursor || loadingMore || loading) return;
        setLoadingMore(true);
        try {
            const data = await getRecipesService(null, undefined, undefined, nextCursor);
            setRecipes(prev => [...prev, ...data.results]);
            setNextCursor(data.next);
        } catch {
            // se reintenta al volver a llegar al final
        } finally {
            setLoadingMore(false);
        }
    };

    const handleSelect = (recipe: Recipe) => {
        if (!recipe.uuid) return;
        if (onSelectMany) {
            const isSelected = selected.some(r => r.uuid === recipe.uuid);
            if (!isSelected && selected.length >= MAX_SELECTED) {
                notify('Son muchas', `Podés sumar hasta ${MAX_SELECTED} recetas por vez.`);
                return;
            }
            setSelected(isSelected ? selected.filter(r => r.uuid !== recipe.uuid) : [...selected, recipe]);
            return;
        }
        onSelect?.(recipe);
        setSearch('');
    };

    const handleConfirm = async () => {
        if (!onSelectMany || saving) return;
        setSaving(true);
        try {
            await onSelectMany(selected, servings);
        } finally {
            setSaving(false);
        }
    };

    const handleClose = () => {
        onClose();
    };

    // Al cerrarse (también después de sumar), la próxima vez arranca de cero.
    useEffect(() => {
        if (visible) return;
        setSearch('');
        setSelected([]);
        setServings(null);
    }, [visible]);

    return (
        <Modal
            visible={visible}
            animationType="slide"
            presentationStyle="pageSheet"
            onRequestClose={closeDialogOr(handleClose)}
        >
            <View className="flex-1 bg-pizca-fondo">
                <View className="flex-row items-center justify-between px-5 pt-5 pb-3">
                    <Text className="font-display text-[26px] text-pizca-marron" accessibilityRole="header">{onSelectMany ? 'Elegí recetas' : 'Elegí una receta'}</Text>
                    <TouchableOpacity onPress={handleClose} className="w-11 h-11 rounded-full bg-pizca-crema items-center justify-center" accessibilityLabel="Cerrar">
                        <X size={20} color="#3F3128" strokeWidth={2.4} />
                    </TouchableOpacity>
                </View>

                <View className="mx-5 mb-3 flex-row items-center gap-2.5 bg-white rounded-[16px] px-4 h-[52px] border border-pizca-linea">
                    <Search size={20} color="#6B5A4E" strokeWidth={2.2} />
                    <TextInput
                        className="flex-1 h-full text-[15px] text-pizca-marron"
                        placeholder="Buscá por nombre o ingrediente"
                        placeholderTextColor="#8C7E70"
                        value={search}
                        onChangeText={setSearch}
                        autoCapitalize="none"
                        accessibilityLabel="Buscar receta"
                    />
                    {search.length > 0 && (
                        <TouchableOpacity onPress={() => setSearch('')} accessibilityLabel="Borrar búsqueda">
                            <X size={18} color="#6B5A4E" />
                        </TouchableOpacity>
                    )}
                </View>

                {loading ? (
                    <View className="flex-1 items-center justify-center">
                        <ActivityIndicator size="large" color="#BE9F00" />
                    </View>
                ) : (
                    <FlatList
                        data={recipes}
                        numColumns={2}
                        keyExtractor={(item) => item.uuid || String(item.id)}
                        contentContainerStyle={{ paddingHorizontal: 20, paddingBottom: 32 }}
                        columnWrapperStyle={{ gap: 12 }}
                        showsVerticalScrollIndicator={false}
                        onEndReached={loadMore}
                        onEndReachedThreshold={0.5}
                        keyboardShouldPersistTaps="handled"
                        ListFooterComponent={loadingMore ? <ActivityIndicator style={{ marginVertical: 16 }} color="#BE9F00" /> : null}
                        ListEmptyComponent={
                            <View className="items-center py-12 gap-2">
                                <Text className="text-lg font-extrabold text-pizca-marron">{search ? 'No encontramos recetas' : 'Todavía no tenés recetas'}</Text>
                                <Text className="text-sm text-pizca-texto2 text-center">{search ? 'Probá con otro nombre o ingrediente.' : 'Agregá una desde el botón + del Inicio.'}</Text>
                            </View>
                        }
                        renderItem={({ item }) => {
                          const isSelected = selected.some(r => r.uuid === item.uuid);
                          return (
                            <Pressable
                                className={`flex-1 bg-white rounded-[20px] overflow-hidden mb-3 max-w-[50%] border-2 ${isSelected ? 'border-pizca-mostaza' : 'border-transparent'}`}
                                style={{ boxShadow: '0 2px 10px rgba(63,49,40,0.08)' }}
                                onPress={() => handleSelect(item)}
                                accessibilityRole={onSelectMany ? 'checkbox' : 'button'}
                                accessibilityState={onSelectMany ? { checked: isSelected } : undefined}
                                accessibilityLabel={item.title}
                            >
                                <RecipeCover source={getRecipeImage(item)} seed={item.uuid || item.id} className="h-[100px]" illustrationSize={48} />
                                <View className="px-3 pt-2 pb-3 gap-0.5">
                                    <Text className="text-sm font-extrabold text-pizca-marron leading-[18px]" numberOfLines={2}>{item.title}</Text>
                                    {recipeMeta(item) ? <Text className="text-xs font-bold text-pizca-texto2">{recipeMeta(item)}</Text> : null}
                                </View>
                                {isSelected ? (
                                    <View className="absolute top-2 right-2 w-7 h-7 rounded-full bg-pizca-albahaca items-center justify-center">
                                        <Check size={16} color="#FFFFFF" strokeWidth={3.2} />
                                    </View>
                                ) : null}
                            </Pressable>
                          );
                        }}
                    />
                )}

                {onSelectMany && selected.length ? (
                    <View
                        className="px-5 pt-3.5 gap-3 bg-pizca-fondo border-t border-pizca-linea"
                        style={{ paddingBottom: Math.max(insets.bottom, 14) + 14 }}
                    >
                        <View className="flex-row items-center justify-between gap-3 min-h-[48px]">
                            <View className="flex-1">
                                <Text className="text-[13px] font-extrabold text-pizca-marron">¿Para cuántas personas?</Text>
                                {servings === null
                                    ? <Text className="text-xs font-bold text-pizca-texto2">Las porciones de cada receta</Text>
                                    : (
                                        <TouchableOpacity onPress={() => setServings(null)} className="self-start py-1" accessibilityRole="button">
                                            <Text className="text-xs font-extrabold text-pizca-mostaza-texto">Usar las de cada receta</Text>
                                        </TouchableOpacity>
                                    )}
                            </View>
                            {servings === null ? (
                                <TouchableOpacity
                                    onPress={() => setServings(Math.max(1, ...selected.map(r => r.servings ?? 1)))}
                                    className="h-10 px-3.5 rounded-[12px] bg-pizca-crema justify-center"
                                    accessibilityRole="button"
                                    accessibilityLabel="Cambiar porciones"
                                >
                                    <Text className="text-sm font-extrabold text-pizca-marron">Cambiar</Text>
                                </TouchableOpacity>
                            ) : <ServingsStepper value={servings} onChange={setServings} />}
                        </View>
                        <Button
                            variant="cook"
                            title={selected.length === 1 ? 'Sumar 1 receta' : `Sumar ${selected.length} recetas`}
                            loading={saving}
                            onPress={handleConfirm}
                        />
                    </View>
                ) : null}
            </View>
          <DialogHost />
        </Modal>
    );
}
