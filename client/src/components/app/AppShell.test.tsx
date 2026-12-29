import "@testing-library/jest-dom/vitest"
import { render, screen } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { describe, expect, it } from "vitest"

import { NotFound } from "@/pages/NotFound"
import { AppLayout } from "./AppLayout"
import { Navbar } from "./Navbar"

function renderLayout(path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<AppLayout />}>
          <Route index element={<p>Home content</p>} />
          <Route path="search" element={<p>Search content</p>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

describe("App shell", () => {
  it("renders navigation, the active route, and the footer", () => {
    renderLayout("/search")
    expect(screen.getByRole("link", { name: /QuadroURL/ })).toHaveAttribute("href", "/")
    expect(screen.getByRole("link", { name: "Shorten" })).toHaveAttribute("href", "/")
    expect(screen.getByRole("link", { name: "Search" })).toHaveAttribute("href", "/search")
    expect(screen.getByRole("link", { name: "Users" })).toHaveAttribute("href", "/users")
    expect(screen.getByRole("link", { name: "Search" })).toHaveClass("bg-muted")
    expect(screen.getByRole("button", { name: "Toggle theme" })).toBeInTheDocument()
    expect(screen.getByText("Search content")).toBeInTheDocument()
    expect(screen.getByText("QuadroURL — link shortening service")).toBeInTheDocument()
  })

  it("renders the navbar standalone and the not-found page", () => {
    const { rerender } = render(
      <MemoryRouter>
        <Navbar />
      </MemoryRouter>,
    )
    expect(screen.getByText("QuadroURL")).toBeInTheDocument()

    rerender(
      <MemoryRouter>
        <NotFound />
      </MemoryRouter>,
    )
    expect(screen.getByText("404")).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Back home" })).toHaveAttribute("href", "/")
  })
})
