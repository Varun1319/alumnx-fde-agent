import React from 'react'
import { createRoot } from 'react-dom/client'
import Chat from './Chat.jsx'
import Dashboard from './Dashboard.jsx'
import './styles.css'

const isDashboard = window.location.pathname.startsWith('/dashboard')
createRoot(document.getElementById('root')).render(isDashboard ? <Dashboard /> : <Chat />)
