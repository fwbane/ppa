import * as React from 'react'
import {
  AppBar,
  Box,
  Button,
  CssBaseline,
  Toolbar,
  Typography,
} from '@mui/material'
import { Routes, Route, useNavigate, useLocation } from 'react-router-dom'
import HomePage from './HomePage.jsx'
import PracticeAnatomyPage from './PracticeAnatomyPage.jsx'
import DetailedAnalysisView from './DetailedAnalysisView.jsx'
import ReferenceDetailsView from './ReferenceDetailsView.jsx'
import ReferenceLibraryPage from './ReferenceLibraryPage.jsx'
import SessionPage from './SessionPage.jsx'
import PerformanceDetailPage from './PerformanceDetailPage.jsx'

function App() {
  const navigate = useNavigate()
  const location = useLocation()

  const navItems = [
    { label: 'Upload/Home', key: 'home', path: '/' },
    { label: 'Practice Anatomy', key: 'practice-anatomy', path: '/practice-anatomy' },
    { label: 'Reference Library', key: 'reference-library', path: '/reference-library' },
  ]

  const getCurrentKey = () => {
    const currentPath = location.pathname
    const item = navItems.find((item) => item.path === currentPath)
    return item ? item.key : 'home'
  }

  const selectedKey = getCurrentKey()

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', minHeight: '100vh' }}>
      <CssBaseline />

      {/* Top app bar with navigation */}
      <AppBar
        position="fixed"
        sx={{
          zIndex: (theme) => theme.zIndex.drawer + 1,
        }}
      >
        <Toolbar>
          <Typography variant="h6" noWrap component="div" sx={{ flexGrow: 1 }}>
            Practice Performance Analyzer
          </Typography>
          {navItems.map((item) => (
            <Button
              key={item.key}
              color={selectedKey === item.key ? 'inherit' : 'secondary'}
              sx={{
                ml: 1,
                textTransform: 'none',
                borderBottom:
                  selectedKey === item.key ? '2px solid white' : 'none',
                borderRadius: 0,
              }}
              onClick={() => navigate(item.path)}
            >
              {item.label}
            </Button>
          ))}
        </Toolbar>
      </AppBar>

      {/* Main content area */}
      <Box
        component="main"
        sx={{
          flexGrow: 1,
          p: 3,
          mt: 8, // space for AppBar
        }}
      >
        <Toolbar />
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/practice-anatomy" element={<PracticeAnatomyPage />} />
          <Route path="/sessions/:sessionId" element={<SessionPage />} />
          <Route
            path="/sessions/:sessionId/performances/:performanceId"
            element={<PerformanceDetailPage />}
          />
          <Route
            path="/analysis/:sessionId"
            element={<DetailedAnalysisView />}
          />
          <Route
            path="/reference/:referenceId"
            element={<ReferenceDetailsView />}
          />
          <Route
            path="/reference-library"
            element={<ReferenceLibraryPage />}
          />
        </Routes>
      </Box>
    </Box>
  )
}

export default App
