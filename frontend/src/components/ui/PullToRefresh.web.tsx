import React, { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, View } from 'react-native';
import { ChevronDown } from 'lucide-react-native';
import { getErrorMessage, notify } from '../../utils/dialogs';
import type { PullToRefreshProps } from './PullToRefresh';

const TRIGGER = 64;       // cuánto tiene que bajar el contenido para actualizar
const MAX_PULL = 110;
const INDICATOR = 40;
const MIN_SPIN_MS = 500;  // que se llegue a ver que actualizó
const EASE = 'transform 200ms ease-out, opacity 200ms ease-out';

/**
 * Versión web (la PWA). react-native-web envuelve el scroll con este componente: llega como
 * `children`, junto con el `style` del ScrollView.
 *
 * Los eventos van directo al DOM porque hay que frenar el rebote de iOS con preventDefault() en el
 * primer touchmove (React los registra pasivos) y para no re-renderizar en cada movimiento.
 */
export const PullToRefresh = ({ onRefresh, offset = 0, style, children }: PullToRefreshProps) => {
  const containerRef = useRef<View>(null);
  const indicatorRef = useRef<View>(null);
  const onRefreshRef = useRef(onRefresh);
  onRefreshRef.current = onRefresh;
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    const container = containerRef.current as unknown as HTMLElement | null;
    const indicator = indicatorRef.current as unknown as HTMLElement | null;
    if (!container || !indicator) return;

    let start: { x: number; y: number } | null = null; // gesto que todavía puede ser un "pull"
    let pulling = false;
    let busy = false;
    let pull = 0;
    let mounted = true;

    const scroller = () => container.lastElementChild as HTMLElement;

    const move = (distance: number, animated: boolean) => {
      pull = distance;
      const content = scroller();
      content.style.transition = indicator.style.transition = animated ? EASE : 'none';
      // Sin transform en reposo: vuelve al que define react-native-web.
      content.style.transform = distance ? `translateY(${distance}px)` : '';
      indicator.style.transform =
        `translateY(${distance - INDICATOR}px) rotate(${distance >= TRIGGER && !busy ? 180 : 0}deg)`;
      indicator.style.opacity = String(Math.min(1, distance / TRIGGER));
    };

    const run = async () => {
      busy = true;
      setRefreshing(true);
      move(TRIGGER, true);
      try {
        await Promise.all([onRefreshRef.current(), new Promise(resolve => setTimeout(resolve, MIN_SPIN_MS))]);
      } catch (e) {
        if (mounted) notify('No pudimos actualizar', getErrorMessage(e, 'Revisá tu conexión y probá de nuevo.'));
      } finally {
        busy = false;
        if (mounted) {
          setRefreshing(false);
          move(0, true);
        }
      }
    };

    const onStart = (e: TouchEvent) => {
      const atTop = scroller().scrollTop <= 0;
      start = !busy && atTop && e.touches.length === 1
        ? { x: e.touches[0].clientX, y: e.touches[0].clientY }
        : null;
    };

    const onMove = (e: TouchEvent) => {
      if (!start) return;
      const dx = e.touches[0].clientX - start.x;
      const dy = e.touches[0].clientY - start.y;
      if (!pulling) {
        if (!dx && !dy) return;
        // Hacia arriba o de costado (los filtros), o el navegador ya está scrolleando: no es nuestro.
        if (dy <= Math.abs(dx) || e.touches.length > 1 || !e.cancelable) {
          start = null;
          return;
        }
        pulling = true;
      }
      if (e.cancelable) e.preventDefault();
      // Con resistencia: cuanto más se baja, menos avanza.
      move(MAX_PULL * (1 - Math.exp(-Math.max(0, dy) / (MAX_PULL * 1.6))), false);
    };

    const finish = (cancelled: boolean) => {
      start = null;
      if (!pulling) return;
      pulling = false;
      if (!cancelled && pull >= TRIGGER) run();
      else move(0, true);
    };
    const onEnd = () => finish(false);
    const onCancel = () => finish(true);

    container.addEventListener('touchstart', onStart, { passive: true });
    container.addEventListener('touchmove', onMove, { passive: false });
    container.addEventListener('touchend', onEnd);
    container.addEventListener('touchcancel', onCancel);
    return () => {
      mounted = false;
      container.removeEventListener('touchstart', onStart);
      container.removeEventListener('touchmove', onMove);
      container.removeEventListener('touchend', onEnd);
      container.removeEventListener('touchcancel', onCancel);
    };
  }, []);

  return (
    <View ref={containerRef} style={[style, { overflow: 'hidden' }]}>
      <View
        ref={indicatorRef}
        pointerEvents="none"
        style={{
          position: 'absolute', zIndex: 1, top: offset, left: '50%', marginLeft: -INDICATOR / 2,
          width: INDICATOR, height: INDICATOR, borderRadius: INDICATOR / 2, opacity: 0,
          alignItems: 'center', justifyContent: 'center',
          backgroundColor: '#FFFFFF', boxShadow: '0 2px 10px rgba(63,49,40,0.18)',
        }}
      >
        {refreshing
          ? <ActivityIndicator size="small" color="#BE9F00" accessibilityLabel="Actualizando" />
          : <ChevronDown size={20} color="#3F3128" strokeWidth={2.4} />}
      </View>
      {children}
    </View>
  );
};
