import contextvars
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

# Il thread della chiamata che il registry sta eseguendo (la chiave del task, dentro un task): per i tool che devono
# sapere in quale conversazione agiscono
current_thread_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("registry_thread", default=None)


class BaseToolRegistry(ABC):
    """Classe base astratta per tutti i registry di tool."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Nome identificativo del registry (es. 'mcp', 'web', 'code')."""
        pass

    @abstractmethod
    def get_tools(self) -> List[Dict[str, Any]]:
        """
        Restituisce la lista di definizioni di tool nel formato:
        [{"name": str, "description": str, "parameters": dict}]
        """
        pass

    @abstractmethod
    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        """
        Esegue un tool specifico di questo registry con gli argomenti forniti.
        """
        pass

    def cannot_run(self, tool_name: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Il risultato al posto della chiamata, se adesso non potrebbe fare niente: si guarda prima di chiedere una
        conferma, che sarebbe inutile."""
        return None

    def internal_tools(self) -> List[Dict[str, Any]]:
        """Tool che il modello non vede: li esegue solo chi annulla (`execute_tool(..., compensation=True)`)."""
        return []
