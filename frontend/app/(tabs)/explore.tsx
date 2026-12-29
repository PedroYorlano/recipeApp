import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, FlatList, Image, LayoutChangeEvent, ScrollView, View, ViewToken } from 'react-native';
import { useFocusEffect, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Text } from '../../src/components/ui/Typography';
import { Button } from '../../src/components/ui/Button';
import { PullToRefresh } from '../../src/components/ui/PullToRefresh';
import { ExploreCard } from '../../src/components/explore/ExploreCard';
import { ILLUSTRATIONS } from '../../src/constants/brand';
import { useTabBarSpace } from '../../src/components/FloatingTabBar';
import { getExploreService, markExploreSeenService } from '../../src/services/api';
import { useSaveSharedRecipe } from '../../src/hooks/useSaveSharedRecipe';
import { shareRecipeLink } from '../../src/utils/shareRecipe';
import { notify } from '../../src/utils/dialogs';
import { Recipe } from '../../src/types';

// Al volver a la pestaña después de este tiempo, el feed arranca de nuevo (con lo publicado mientras tanto).
const STALE_MS = 30 * 60 * 1000;
const SEEN_FLUSH_MS = 5000;
const VIEWABILITY = { itemVisiblePercentThreshold: 80, minimumViewTime: 1000 };

type Row = Recipe | { end: true };
const isEnd = (row: Row): row is { end: true } => 'end' in row;

/** Explorar: recetas que publicaron otras personas, una a la vez y a pantalla completa. */
export default function ExplorePage() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const tabBarSpace = useTabBarSpace();
  const { save, savingUuid } = useSaveSharedRecipe();

  const [height, setHeight] = useState(0);
  const [items, setItems] = useState<Recipe[]>([]);
  const [nextPage, setNextPage] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [failed, setFailed] = useState(false);

  const listRef = useRef<FlatList<Row>>(null);
  const cutoffRef = useRef<string | undefined>(undefined);
  const loadedAtRef = useRef(0);
  const busyRef = useRef(false);
  // Cada arranque del feed tiene un número: una página pedida antes de actualizar no se suma al feed nuevo.
  const feedIdRef = useRef(0);

  // --- Carga ---

  const fetchFirst = useCallback(async () => {
    const feedId = ++feedIdRef.current;
    busyRef.current = true;
    try {
      const data = await getExploreService();
      if (feedId !== feedIdRef.current) return;
      setFailed(false);
      cutoffRef.current = data.cutoff;
      loadedAtRef.current = Date.now();
      setItems(data.results);
      setNextPage(data.next_page);
      listRef.current?.scrollToOffset({ offset: 0, animated: false });
    } finally {
      if (feedId === feedIdRef.current) busyRef.current = false;
    }
  }, []);

  const loadFirst = useCallback(async () => {
    setLoading(true);
    setFailed(false);
    try {
      await fetchFirst();
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [fetchFirst]);

  const loadMore = useCallback(async () => {
    if (nextPage === null || busyRef.current) return;
    const feedId = feedIdRef.current;
    busyRef.current = true;
    setLoadingMore(true);
    try {
      const data = await getExploreService(cutoffRef.current, nextPage);
      if (feedId !== feedIdRef.current) return;
      // Por las dudas, sin repetidas (una receta que se despublicó puede correr el orden).
      setItems(prev => {
        const known = new Set(prev.map(r => r.id));
        return [...prev, ...data.results.filter(r => !known.has(r.id))];
      });
      setNextPage(data.next_page);
    } catch {
      // Se reintenta solo al seguir scrolleando.
    } finally {
      if (feedId === feedIdRef.current) busyRef.current = false;
      setLoadingMore(false);
    }
  }, [nextPage]);

  // --- Vistas: se juntan y se mandan en lote ---

  const pendingSeen = useRef(new Set<number>());
  const flushSeen = useCallback(async () => {
    const ids = [...pendingSeen.current];
    if (!ids.length) return;
    pendingSeen.current.clear();
    await markExploreSeenService(ids).catch(() => {});
  }, []);

  // Primero se avisa qué se vio, para que arriba salga lo nuevo.
  const refresh = useCallback(async () => {
    await flushSeen();
    await fetchFirst();
  }, [flushSeen, fetchFirst]);

  const onViewableItemsChanged = useRef(({ viewableItems }: { viewableItems: ViewToken<Row>[] }) => {
    for (const { item } of viewableItems) {
      if (item && !isEnd(item) && item.id) pendingSeen.current.add(item.id);
    }
  }).current;

  useFocusEffect(useCallback(() => {
    if (!loadedAtRef.current || Date.now() - loadedAtRef.current > STALE_MS) loadFirst();
    const timer = setInterval(flushSeen, SEEN_FLUSH_MS);
    return () => {
      clearInterval(timer);
      flushSeen();
    };
  }, [loadFirst, flushSeen]));

  useEffect(() => () => { flushSeen(); }, [flushSeen]);

  // --- Acciones ---

  const open = useCallback((recipe: Recipe) => router.push(`/receta/${recipe.uuid}`), [router]);

  const handleSave = useCallback(async (recipe: Recipe) => {
    if (recipe.saved_uuid) {
      router.push(`/receta/${recipe.saved_uuid}`);
      return;
    }
    const copy = await save(recipe);
    if (!copy) return;
    setItems(prev => prev.map(r => (r.id === recipe.id
      ? { ...r, saved_uuid: copy.uuid, saved_count: (r.saved_count ?? 0) + 1 }
      : r)));
    notify('Guardada en tu recetario', 'La vas a encontrar en Inicio. Podés editarla y sumarla a la semana.', undefined, 'success');
  }, [save, router]);

  const renderItem = useCallback(({ item }: { item: Row }) => {
    if (isEnd(item)) {
      return (
        <EndCard height={height} bottomInset={tabBarSpace} onRestart={loadFirst} onPublish={() => router.push('/(tabs)')} />
      );
    }
    return (
      <ExploreCard
        recipe={item}
        height={height}
        bottomInset={tabBarSpace}
        onOpen={open}
        onSave={handleSave}
        onShare={shareRecipeLink}
        saving={savingUuid === item.uuid}
      />
    );
  }, [height, tabBarSpace, open, handleSave, savingUuid, loadFirst, router]);

  const onLayout = (e: LayoutChangeEvent) => setHeight(Math.round(e.nativeEvent.layout.height));

  // --- Estados ---

  let content: React.ReactNode = null;
  if (!height || (loading && !items.length)) {
    content = (
      <View className="flex-1 items-center justify-center bg-pizca-fondo">
        <ActivityIndicator size="large" color="#BE9F00" />
      </View>
    );
  } else if (failed && !items.length) {
    content = (
      <Message
        illustration={ILLUSTRATIONS.berenjena}
        title="No pudimos cargar Explorar"
        body="Revisá tu conexión y probá de nuevo."
        action={<Button title="Reintentar" onPress={loadFirst} />}
        topInset={insets.top}
        bottomInset={tabBarSpace}
        onRefresh={refresh}
      />
    );
  } else if (!items.length) {
    content = (
      <Message
        illustration={ILLUSTRATIONS.frutilla}
        title="Todavía no hay recetas publicadas"
        body="Abrí una de tus recetas y tocá “Publicar en Explorar” para ser de las primeras."
        action={<Button title="Ir a mis recetas" onPress={() => router.push('/(tabs)')} />}
        topInset={insets.top}
        bottomInset={tabBarSpace}
        onRefresh={refresh}
      />
    );
  } else {
    const rows: Row[] = nextPage === null ? [...items, { end: true }] : items;
    content = (
      <FlatList
        ref={listRef}
        data={rows}
        keyExtractor={row => (isEnd(row) ? 'end' : row.uuid)}
        renderItem={renderItem}
        refreshControl={<PullToRefresh onRefresh={refresh} offset={insets.top} />}
        pagingEnabled
        snapToInterval={height}
        snapToAlignment="start"
        decelerationRate="fast"
        disableIntervalMomentum
        showsVerticalScrollIndicator={false}
        getItemLayout={(_, index) => ({ length: height, offset: height * index, index })}
        onEndReached={loadMore}
        onEndReachedThreshold={2}
        onViewableItemsChanged={onViewableItemsChanged}
        viewabilityConfig={VIEWABILITY}
        windowSize={5}
        initialNumToRender={2}
        maxToRenderPerBatch={3}
        ListFooterComponent={loadingMore ? <ActivityIndicator className="py-4" color="#BE9F00" /> : null}
      />
    );
  }

  return (
    <View className="flex-1 bg-pizca-marron" onLayout={onLayout}>
      {content}
      {items.length ? (
        <View className="absolute left-5" style={{ top: insets.top + 12 }} pointerEvents="none">
          <Text className="font-display text-[26px] text-white" style={{ textShadowColor: 'rgba(0,0,0,0.35)', textShadowRadius: 8 }}>
            Explorar
          </Text>
        </View>
      ) : null}
    </View>
  );
}

const Message = ({ illustration, title, body, action, topInset, bottomInset, onRefresh }: {
  illustration: number; title: string; body: string; action: React.ReactNode; topInset: number; bottomInset: number;
  onRefresh: () => Promise<void>;
}) => (
  <ScrollView
    className="flex-1 bg-pizca-fondo"
    contentContainerStyle={{ flexGrow: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 32, gap: 8, paddingBottom: bottomInset }}
    refreshControl={<PullToRefresh onRefresh={onRefresh} offset={topInset} />}
  >
    <Image source={illustration} style={{ width: 64, height: 70, marginBottom: 12 }} resizeMode="contain" />
    <Text className="font-display text-[28px] leading-[32px] text-pizca-marron text-center">{title}</Text>
    <Text className="text-[15px] leading-[22px] text-pizca-texto2 text-center mb-4">{body}</Text>
    {action}
  </ScrollView>
);

const EndCard = ({ height, bottomInset, onRestart, onPublish }: {
  height: number; bottomInset: number; onRestart: () => void; onPublish: () => void;
}) => (
  <View style={{ height, paddingBottom: bottomInset }} className="items-center justify-center px-8 gap-2 bg-pizca-fondo">
    <Image source={ILLUSTRATIONS.remolacha} style={{ width: 70, height: 64, marginBottom: 12 }} resizeMode="contain" />
    <Text className="font-display text-[28px] leading-[32px] text-pizca-marron text-center">Viste todo lo nuevo</Text>
    <Text className="text-[15px] leading-[22px] text-pizca-texto2 text-center mb-4">
      Volvé en un rato, o publicá una receta tuya para que otros la descubran.
    </Text>
    <View className="w-full max-w-[320px] gap-2">
      <Button title="Publicar una mía" onPress={onPublish} />
      <Button title="Volver a empezar" variant="outline" onPress={onRestart} />
    </View>
  </View>
);
