export type AgentRoute =
    | 'analizar_resena'
    | 'consultar_modelo'
    | 'pedir_info'
    | 'fuera_de_alcance'

export type AgentResponse = {
    id: string
    ruta: AgentRoute
    respuesta: string
    prediccion: { stars: number; confidence: number } | null
    traza: Record<string, unknown>[]
}

export async function consultarAgente(mensaje: string): Promise<AgentResponse> {
    let respuesta: Response
    try {
        respuesta = await fetch('/api/v1/agent', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ message: mensaje }),
        })
    } catch {
        throw new Error('No se pudo conectar con el servicio. Comprueba que esté iniciado.')
    }

    if (!respuesta.ok) {
        const datos: { detail?: unknown } = await respuesta.json().catch(() => ({}))
        if (respuesta.status === 422) {
            throw new Error('El mensaje debe tener entre 3 y 2000 caracteres.')
        }
        throw new Error(typeof datos.detail === 'string'
            ? datos.detail
            : `No se pudo completar la consulta. Código: ${respuesta.status}.`)
    }
    return respuesta.json()
}
