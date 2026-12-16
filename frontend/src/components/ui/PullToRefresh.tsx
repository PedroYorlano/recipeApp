import React, { useState } from 'react';
import { RefreshControl, RefreshControlProps } from 'react-native';
import { getErrorMessage, notify } from '../../utils/dialogs';

export interface PullToRefreshProps extends Omit<RefreshControlProps, 'refreshing' | 'onRefresh'> {
  /** Si tira un error se avisa con un cartel; lo que ya estaba en pantalla queda. */
  onRefresh: () => Promise<unknown>;
  /** Dónde aparece el indicador: para pantallas que llegan hasta debajo de la barra de estado. */
  offset?: number;
}

/**
 * Deslizar hacia abajo para actualizar. Se pasa como `refreshControl` de un ScrollView o FlatList
 * vertical, que le agrega sus propias props (por eso el `...rest`).
 * La web usa PullToRefresh.web.tsx: el RefreshControl de react-native-web no hace nada.
 */
export const PullToRefresh = ({ onRefresh, offset = 0, ...rest }: PullToRefreshProps) => {
  const [refreshing, setRefreshing] = useState(false);

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      await onRefresh();
    } catch (e) {
      notify('No pudimos actualizar', getErrorMessage(e, 'Revisá tu conexión y probá de nuevo.'));
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <RefreshControl
      {...rest}
      refreshing={refreshing}
      onRefresh={handleRefresh}
      progressViewOffset={offset}
      tintColor="#BE9F00"
      colors={['#BE9F00']}
    />
  );
};
