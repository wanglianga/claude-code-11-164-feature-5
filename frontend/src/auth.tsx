import { createContext, useContext, useState, type ReactNode } from 'react'
import { api, clearSession, getStoredEmployee, setSession, type Employee } from './api'

interface AuthCtx {
  employee: Employee | null
  login: (employeeNo: string, password: string) => Promise<Employee>
  logout: () => void
  refreshMe: () => Promise<void>
}

const Ctx = createContext<AuthCtx | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [employee, setEmployee] = useState<Employee | null>(() => getStoredEmployee())

  async function login(employeeNo: string, password: string) {
    const data = await api<{ token: string; employee: Employee }>('POST', '/auth/login', {
      employee_no: employeeNo,
      password,
    })
    setSession(data.token, data.employee)
    setEmployee(data.employee)
    return data.employee
  }

  function logout() {
    clearSession()
    setEmployee(null)
  }

  async function refreshMe() {
    try {
      const me = await api<Employee>('GET', '/auth/me')
      setEmployee(me)
    } catch {
      logout()
    }
  }

  return <Ctx.Provider value={{ employee, login, logout, refreshMe }}>{children}</Ctx.Provider>
}

export function useAuth(): AuthCtx {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useAuth must be used within AuthProvider')
  return ctx
}
