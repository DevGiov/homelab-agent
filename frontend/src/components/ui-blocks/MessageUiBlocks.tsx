import React from 'react';
import type { UiBlock } from '../../api/ui';
import { UiBlockCard, type UiBlockCardProps } from './UiBlockCard';

interface MessageUiBlocksProps {
  blocks?: UiBlock[];
  /** L'opzione scelta di ogni blocco (`block_id` → `option_id`). */
  chosen?: ReadonlyMap<string, string>;
  onChoose?: UiBlockCardProps['onChoose'];
}

/** I blocchi di una risposta, sopra il suo testo. */
export const MessageUiBlocks: React.FC<MessageUiBlocksProps> = ({ blocks, chosen, onChoose }) => (
  <>
    {blocks?.map((block) => (
      <UiBlockCard key={block.id} block={block} chosen={chosen?.get(block.id)} onChoose={chosen?.has(block.id) ? undefined : onChoose} />
    ))}
  </>
);
