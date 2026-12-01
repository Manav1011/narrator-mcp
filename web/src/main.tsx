import { createRoot } from 'react-dom/client'
import { TooltipProvider } from '@/components/ui/tooltip'
import { Toaster } from '@/components/ui/sonner'
import App from './App'
import { SharedView } from './SharedView'
import './theme.css'

const shared = location.pathname.match(/^\/view\/([^/]+)\/?$/)?.[1]

createRoot(document.getElementById('root')!).render(
  <TooltipProvider>
    {shared ? <SharedView id={shared} /> : <App />}
    <Toaster position="bottom-center" />
  </TooltipProvider>,
)
