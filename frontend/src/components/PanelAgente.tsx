import { useState } from 'react'

import { consultarAgente } from '../services/agent'
import type { AgentResponse, AgentRoute } from '../services/agent'

const ETIQUETAS_RUTA: Record<AgentRoute, string> = {
  analizar_resena: 'Análisis de reseña',
  consultar_modelo: 'Consulta del modelo',
  pedir_info: 'Falta información',
  fuera_de_alcance: 'Fuera de alcance',
}

const EJEMPLOS = [
  'Analiza esta reseña y sugiéreme una respuesta: la batería dura poco y llegó rayado.',
  '¿Qué tan preciso es el modelo?',
  'Analiza mi reseña por favor',
  'Escríbeme un poema sobre el mar',
]

export default function PanelAgente() {
  const [mensaje, setMensaje] = useState('')
  const [cargando, setCargando] = useState(false)
  const [error, setError] = useState('')
  const [resultado, setResultado] = useState<AgentResponse | null>(null)

  async function enviar() {
    const limpio = mensaje.trim()
    setError('')
    setResultado(null)
    if (limpio.length < 3 || limpio.length > 2000) {
      setError('El mensaje debe tener entre 3 y 2000 caracteres.')
      return
    }
    setCargando(true)
    try {
      setResultado(await consultarAgente(limpio))
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Ocurrió un error inesperado.')
    } finally {
      setCargando(false)
    }
  }

  return (
    <section className="card border-0 shadow-sm mb-4" aria-labelledby="titulo-agente">
      <div className="card-body p-4">
        <h2 id="titulo-agente" className="h5 mb-1">Asistente de reseñas</h2>
        <p className="text-secondary small">
          Pega una reseña con lo que necesitas, o pregunta por el modelo.
        </p>

        <form noValidate onSubmit={(e) => { e.preventDefault(); void enviar() }}>
          <label htmlFor="mensaje-agente" className="form-label">Mensaje</label>
          <textarea
            id="mensaje-agente"
            className="form-control mb-2"
            rows={3}
            maxLength={2000}
            value={mensaje}
            disabled={cargando}
            onChange={(e) => setMensaje(e.target.value)}
          />
          <div className="d-flex flex-wrap gap-2 mb-3">
            {EJEMPLOS.map((ejemplo) => (
              <button key={ejemplo} type="button" className="btn btn-sm btn-outline-secondary"
                disabled={cargando} onClick={() => setMensaje(ejemplo)}>
                {ejemplo.length > 40 ? `${ejemplo.slice(0, 40)}…` : ejemplo}
              </button>
            ))}
          </div>
          {error && <div className="alert alert-danger" role="alert">{error}</div>}
          <button type="submit" className="btn btn-primary" disabled={cargando}>
            {cargando ? 'Pensando...' : 'Preguntar al asistente'}
          </button>
        </form>

        <div aria-live="polite" aria-busy={cargando}>
          {resultado && (
            <div className="mt-4">
              <span className="badge text-bg-info mb-2">
                Ruta: {ETIQUETAS_RUTA[resultado.ruta]}
              </span>
              <p className="texto-resena bg-light rounded p-3">{resultado.respuesta}</p>
              <details>
                <summary className="small text-secondary">
                  Registro de la ejecución {resultado.id}
                </summary>
                <pre className="small bg-light rounded p-2 mt-2">
                  {JSON.stringify(resultado.traza, null, 2)}
                </pre>
              </details>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
