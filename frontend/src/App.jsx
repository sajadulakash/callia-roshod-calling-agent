import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { useAuth } from './context/AuthContext.jsx';
import { AppProvider } from './context/AppContext.jsx';
import Layout from './components/Layout.jsx';
import { Loading } from './components/common.jsx';
import Login from './pages/Login.jsx';
import Overview from './pages/Overview.jsx';
import LiveCalls from './pages/LiveCalls.jsx';
import Queue from './pages/Queue.jsx';
import Employees from './pages/Employees.jsx';
import EmployeeDetail from './pages/EmployeeDetail.jsx';
import Calls from './pages/Calls.jsx';
import CallDetail from './pages/CallDetail.jsx';
import Records from './pages/Records.jsx';
import RecordDetail from './pages/RecordDetail.jsx';
import Prices from './pages/Prices.jsx';
import Campaigns from './pages/Campaigns.jsx';
import CallSettings from './pages/CallSettings.jsx';
import CreditLists from './pages/CreditLists.jsx';

function RequireAuth({ children }) {
  const { user, checking } = useAuth();
  const location = useLocation();
  if (checking) return <Loading label="Checking your login…" />;
  if (!user) return <Navigate to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} replace />;
  return <AppProvider>{children}</AppProvider>;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route index element={<Overview />} />
        <Route path="live" element={<LiveCalls />} />
        <Route path="queue" element={<Queue />} />
        <Route path="employees" element={<Employees />} />
        <Route path="employees/:id" element={<EmployeeDetail />} />
        <Route path="credit-lists" element={<CreditLists />} />
        <Route path="calls" element={<Calls />} />
        <Route path="calls/:id" element={<CallDetail />} />
        <Route path="records" element={<Records />} />
        <Route path="records/:id" element={<RecordDetail />} />
        <Route path="prices" element={<Prices />} />
        <Route path="campaigns" element={<Campaigns />} />
        <Route path="call-settings" element={<CallSettings />} />
        <Route path="settings" element={<Navigate to="/call-settings" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
