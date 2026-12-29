import { Check, X } from 'lucide-react'

type ToastProps = {
  message: string
  onClose: () => void
  open: boolean
}

export function Toast({ message, onClose, open }: ToastProps) {
  if (!open) return null

  return (
    <div aria-live="polite" className="toast" role="status">
      <Check aria-hidden="true" className="toast__icon" size={17} />
      <span>{message}</span>
      <button aria-label="Dismiss notification" className="icon-button" onClick={onClose} type="button">
        <X size={16} />
      </button>
    </div>
  )
}
