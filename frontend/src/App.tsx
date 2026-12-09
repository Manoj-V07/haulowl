import { Navigate, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Toaster } from 'sonner';
import { useAuthStore } from '@/store/authStore';
import { AppShell } from '@/components/layout/AppShell';
import { LoginPage } from '@/pages/LoginPage';
import { DashboardPage } from '@/pages/DashboardPage';
import { LiveFleetPage } from '@/pages/LiveFleetPage';
import { DriverCommandPage } from '@/pages/DriverCommandPage';
import { VehiclesPage } from '@/pages/VehiclesPage';
import { VehicleDigitalTwinPage } from '@/pages/VehicleDigitalTwinPage';
import { DriversPage } from '@/pages/DriversPage';
import { TripsDispatchPage } from '@/pages/TripsDispatchPage';
import { AgentCommandPage } from '@/pages/AgentCommandPage';
import { IncidentsPage } from '@/pages/IncidentsPage';
import { IncidentDetailPage } from '@/pages/IncidentDetailPage';
import { RecoveryPage } from '@/pages/RecoveryPage';
import { SmartStopsPage } from '@/pages/SmartStopsPage';
import { RouteSafetyPage } from '@/pages/RouteSafetyPage';
import { AnalyticsPage } from '@/pages/AnalyticsPage';
import { NotificationsPage } from '@/pages/NotificationsPage';
import { AuditLogsPage } from '@/pages/AuditLogsPage';
import { SettingsPage } from '@/pages/SettingsPage';
import type { UserRole } from '@/types/haulowl';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 3000,
    },
  },
});

function RequireAuth({
  children,
  allowedRoles,
}: {
  children: React.ReactNode;
  allowedRoles?: UserRole[];
}) {
  const { token, role } = useAuthStore();
  if (!token || !role) {
    return <Navigate to="/login" replace />;
  }
  if (allowedRoles && !allowedRoles.includes(role)) {
    return <Navigate to={role === 'driver' ? '/driver' : role === 'fleet_operator' ? '/vehicles' : '/'} replace />;
  }
  return <>{children}</>;
}

function DefaultHome() {
  const { role } = useAuthStore();
  if (role === 'driver') return <Navigate to="/driver" replace />;
  if (role === 'fleet_operator') return <Navigate to="/vehicles" replace />;
  return <DashboardPage />;
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          path="/"
          element={
            <RequireAuth>
              <AppShell />
            </RequireAuth>
          }
        >
          <Route index element={<DefaultHome />} />
          <Route
            path="live-fleet"
            element={
              <RequireAuth allowedRoles={['dispatcher']}>
                <LiveFleetPage />
              </RequireAuth>
            }
          />
          <Route
            path="driver"
            element={
              <RequireAuth allowedRoles={['driver', 'dispatcher']}>
                <DriverCommandPage />
              </RequireAuth>
            }
          />
          <Route
            path="driver/:vehicleId"
            element={
              <RequireAuth allowedRoles={['driver', 'dispatcher']}>
                <DriverCommandPage />
              </RequireAuth>
            }
          />
          <Route
            path="vehicles"
            element={
              <RequireAuth allowedRoles={['dispatcher', 'driver', 'fleet_operator']}>
                <VehiclesPage />
              </RequireAuth>
            }
          />
          <Route
            path="vehicles/:vehicleId"
            element={
              <RequireAuth allowedRoles={['dispatcher', 'driver', 'fleet_operator']}>
                <VehicleDigitalTwinPage />
              </RequireAuth>
            }
          />
          <Route
            path="drivers"
            element={
              <RequireAuth allowedRoles={['dispatcher']}>
                <DriversPage />
              </RequireAuth>
            }
          />
          <Route
            path="trips"
            element={
              <RequireAuth allowedRoles={['dispatcher', 'fleet_operator']}>
                <TripsDispatchPage />
              </RequireAuth>
            }
          />
          <Route
            path="agents"
            element={
              <RequireAuth allowedRoles={['dispatcher']}>
                <AgentCommandPage />
              </RequireAuth>
            }
          />
          <Route
            path="incidents"
            element={
              <RequireAuth allowedRoles={['dispatcher']}>
                <IncidentsPage />
              </RequireAuth>
            }
          />
          <Route
            path="incidents/:incidentId"
            element={
              <RequireAuth allowedRoles={['dispatcher']}>
                <IncidentDetailPage />
              </RequireAuth>
            }
          />
          <Route
            path="recovery"
            element={
              <RequireAuth allowedRoles={['dispatcher']}>
                <RecoveryPage />
              </RequireAuth>
            }
          />
          <Route
            path="smart-stops"
            element={
              <RequireAuth allowedRoles={['dispatcher', 'driver']}>
                <SmartStopsPage />
              </RequireAuth>
            }
          />
          <Route
            path="safety"
            element={
              <RequireAuth allowedRoles={['dispatcher', 'driver']}>
                <RouteSafetyPage />
              </RequireAuth>
            }
          />
          <Route
            path="analytics"
            element={
              <RequireAuth allowedRoles={['dispatcher']}>
                <AnalyticsPage />
              </RequireAuth>
            }
          />
          <Route path="notifications" element={<NotificationsPage />} />
          <Route
            path="audit-logs"
            element={
              <RequireAuth allowedRoles={['dispatcher']}>
                <AuditLogsPage />
              </RequireAuth>
            }
          />
          <Route path="settings" element={<SettingsPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      <Toaster theme="dark" position="bottom-right" richColors />
    </QueryClientProvider>
  );
}

export default App;
