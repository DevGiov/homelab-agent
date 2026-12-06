import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { CatalogProvider } from '../../api/providers';
import type { ModelCatalog } from '../../hooks/useModelCatalog';
import { PromptEditor } from './PromptEditor';

const selectorProps = vi.hoisted(() => ({ current: null as null | { align?: string } }));
vi.mock('../ModelSelector', () => ({
  ModelSelector: (props: { align?: string }) => {
    selectorProps.current = props;
    return null;
  },
}));

const provider = { name: 'llamacpp', display_name: 'llama', kind: 'openai_compat', cloud: false, clearance: 'private', healthy: true, models: [] } as CatalogProvider;
const models = { modelDetails: [], providers: [provider], refreshModels: vi.fn() } as unknown as ModelCatalog;

describe('PromptEditor: menu del modello', () => {
  afterEach(cleanup);

  it('il menu si apre verso destra (align left): il selettore sta nel fumetto, a sinistra, e un menu ancorato a destra uscirebbe dallo schermo', () => {
    render(
      <PromptEditor
        message={{ id: 'm1', sender: 'user', content: 'ciao', timestamp: '10:00' }}
        defaults={{ mode: 'auto', model: null }}
        models={models}
        onSubmit={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    expect(selectorProps.current?.align).toBe('left');
  });
});
