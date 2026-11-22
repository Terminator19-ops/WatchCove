import { Routes, Route, Link } from "react-router-dom";
import UploadPage from "./pages/uploadpage.jsx";
import LibraryPage from "./pages/librarypage.jsx";
import PlayerPage from "./pages/playerpage.jsx";

function App() {
  return (
    <div>
      <nav style={{ marginBottom: "20px", padding: "10px", borderBottom: "1px solid #ccc" }}>
        <Link to="/" style={{ marginRight: "15px" }}>
          <button>Home</button>
        </Link>
        <Link to="/upload" style={{ marginRight: "15px" }}>
          <button>Upload</button>
        </Link>
        <Link to="/library" style={{ marginRight: "15px" }}>
          <button>Library</button>
        </Link>
        <Link to="/player">
          <button>Player</button>
        </Link>
      </nav>

      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/upload" element={<UploadPage />} />
        <Route path="/library" element={<LibraryPage />} />
        <Route path="/player" element={<PlayerPage />} />
        <Route path="/player/:videoId" element={<PlayerPage />} />
      </Routes>
    </div>
  );
}

function HomePage() {
  return (
    <div>
      <h1>Welcome to WatchCove</h1>
      <p>Your video streaming platform</p>
      <div style={{ marginTop: "20px" }}>
        <Link to="/upload">
          <button>Go to Upload Page</button>
        </Link>
        <Link to="/library" style={{ marginLeft: "10px" }}>
          <button>Go to Library</button>
        </Link>
        <Link to="/player" style={{ marginLeft: "10px" }}>
          <button>Go to Player</button>
        </Link>
      </div>
    </div>
  );
}

export default App;