import { createRoot } from 'react-dom/client'
import { TooltipProvider } from '@/components/ui/tooltip'
import { Toaster } from '@/components/ui/sonner'
import App from './App'
import './theme.css'

createRoot(document.getElementById('root')!).render(
  <TooltipProvider>
    <App />
    <Toaster position="bottom-center" />
  </TooltipProvider>,
)
