"""LLM guionado (el del Módulo 6): permite probar sin API key ni red."""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda

from app.agents.supervisor import DecisionSupervisor


class LLMGuionado(BaseChatModel):
    """El router sigue las guardas del grafo; cada especialista llama una herramienta."""

    falla: bool = False
    demora: float = 0

    @property
    def _llm_type(self) -> str:
        return "guionado"

    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema: Any, **kwargs):
        def decidir(_):
            return DecisionSupervisor(razon="guion", siguiente="FINALIZAR")

        return RunnableLambda(decidir)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        import asyncio

        await asyncio.sleep(self.demora)
        return self._generate(messages)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.falla:
            raise RuntimeError("proveedor caído")
        sistema = messages[0].text
        if isinstance(messages[-1], ToolMessage):
            msg = AIMessage(f"resultado: {messages[-1].text}")
        elif "agente INVESTIGADOR" in sistema:
            msg = self._tool("buscar_base_documental", {"consulta": "Andina 2024"})
        elif "agente ANALISTA" in sistema:
            msg = self._tool("participacion_porcentual", {"parte": 24273, "total": 148000})
        else:
            msg = AIMessage("informe final")
        return ChatResult(generations=[ChatGeneration(message=msg)])

    @staticmethod
    def _tool(nombre, args):
        return AIMessage("", tool_calls=[{"name": nombre, "args": args, "id": "t1"}])
